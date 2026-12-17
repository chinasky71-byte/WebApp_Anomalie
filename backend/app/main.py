"""Applicazione FastAPI: un solo processo che serve le API (e, dalla Fase 2, il frontend)."""
from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import allegati
from .config import Settings
from .db import Database
from .frontend import mount_frontend
from .routers import admin, anomalie, auth, causali, invii
from .security import Passwords

UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
FRONTEND_DIR = Path(__file__).resolve().parent.parent.parent / "frontend"


def _origin_allowed(request: Request, settings: Settings) -> bool:
    """Controllo dell'header Origin sulle richieste che modificano dati (anche il login).

    Se il browser invia Origin, deve coincidere con l'host servito o con un'origine
    configurata. Senza Origin (client non browser) decide il token CSRF.
    """
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin == "null":
        return False
    origin = origin.rstrip("/")
    if origin in settings.allowed_origins:
        return True
    host = request.headers.get("host", "")
    return bool(host) and urlsplit(origin).netloc.lower() == host.lower()


def _setup_security_log() -> None:
    """Righe «registro.sicurezza» su stderr (journal di systemd), lette da fail2ban."""
    log = logging.getLogger("registro.sicurezza")
    if not log.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(levelname)s registro.sicurezza: %(message)s"))
        log.addHandler(handler)
        log.setLevel(logging.INFO)
        log.propagate = False


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    settings.validate()
    _setup_security_log()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db = Database(settings.db_path, settings.db_key)
        db.migrate()
        app.state.db = db
        try:
            yield
        finally:
            db.close()

    app = FastAPI(
        title="Registro Anomalie",
        version="0.1.0",
        lifespan=lifespan,
        docs_url=None,  # niente documentazione interattiva esposta in produzione
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.passwords = Passwords(settings)

    @app.middleware("http")
    async def security_middleware(request: Request, call_next):
        if request.method in UNSAFE_METHODS and not _origin_allowed(request, settings):
            return JSONResponse({"detail": "Origine della richiesta non consentita"}, status_code=403)
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        h.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
            "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'",
        )
        if request.url.path.startswith("/api/"):
            h["Cache-Control"] = "no-store"
        else:
            # index.html e URL senza versione: il browser ricontrolla sempre (ETag, risposta 304);
            # i file sotto /v/<versione>/ hanno già la loro cache lunga (vedi frontend.py)
            h.setdefault("Cache-Control", "no-cache")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        errors = {}
        for e in exc.errors():
            loc = [str(p) for p in e.get("loc", ()) if p not in ("body", "query", "path")]
            errors[".".join(loc) or "richiesta"] = e.get("msg", "valore non valido")
        return JSONResponse(
            {"detail": {"message": "Richiesta non valida", "errors": errors}}, status_code=422
        )

    @app.get("/api/health", tags=["sistema"])
    def health(request: Request):
        with request.app.state.db.read() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(causali.router)
    app.include_router(anomalie.router)
    app.include_router(admin.router)
    app.include_router(invii.router)
    app.include_router(allegati.router)

    # Frontend statico (Fase 2): servito dallo stesso processo se presente
    if FRONTEND_DIR.is_dir():
        app.state.frontend = mount_frontend(app, FRONTEND_DIR)

    return app
