"""Dipendenze FastAPI: utente autenticato, CSRF, ruoli."""
from __future__ import annotations

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from .config import Settings
from .db import Database
from .security import Passwords, SessionInfo, csrf_matches, load_session

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class CurrentUser:
    id: int
    username: str
    display_name: str
    role: str
    must_change_password: bool
    session: SessionInfo
    scansioni: bool = True
    scansioni_file_unico: bool = False

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_passwords(request: Request) -> Passwords:
    return request.app.state.passwords


def client_ip(request: Request) -> str:
    # Uvicorn (app.cli serve) applica X-Forwarded-For solo se la richiesta arriva da Caddy (127.0.0.1)
    return request.client.host if request.client else "sconosciuto"


def _unauthorized() -> HTTPException:
    return HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Sessione assente o scaduta: accedi di nuovo")


def _load_user(request: Request) -> CurrentUser:
    settings: Settings = request.app.state.settings
    db: Database = request.app.state.db
    token = request.cookies.get(settings.session_cookie_name)
    with db.tx() as conn:
        sess = load_session(conn, settings, token)
        if sess is None:
            raise _unauthorized()
        row = conn.execute(
            "SELECT id, username, display_name, role, active, must_change_password, scansioni,"
            " scansioni_file_unico FROM users WHERE id = ?",
            (sess.user_id,),
        ).fetchone()
        if row is None or not row["active"]:
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (sess.user_id,))
            raise _unauthorized()
    user = CurrentUser(
        id=row["id"],
        username=row["username"],
        display_name=row["display_name"],
        role=row["role"],
        must_change_password=bool(row["must_change_password"]),
        session=sess,
        scansioni=bool(row["scansioni"]),
        scansioni_file_unico=bool(row["scansioni_file_unico"]),
    )
    # Ogni richiesta che modifica dati deve portare il token CSRF della sessione
    if request.method not in SAFE_METHODS:
        if not csrf_matches(sess.csrf_token, request.headers.get("x-csrf-token")):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Token CSRF mancante o non valido")
    request.state.user = user
    return user


def session_user(request: Request) -> CurrentUser:
    """Utente autenticato, anche se deve ancora cambiare la password."""
    return _load_user(request)


def current_user(user: CurrentUser = Depends(session_user)) -> CurrentUser:
    """Utente autenticato e operativo (password già cambiata al primo accesso)."""
    if user.must_change_password:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail="Cambio password obbligatorio prima di continuare",
            headers={"X-Password-Change-Required": "1"},
        )
    return user


def require_admin(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Funzione riservata all'amministratore")
    return user
