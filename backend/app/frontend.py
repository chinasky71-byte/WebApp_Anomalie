"""Frontend statico con una cache del browser corretta, senza passaggio di build.

- ``index.html`` viene sempre ricontrollato (``Cache-Control: no-cache`` + ``ETag``): se non è
  cambiato il server risponde 304 senza corpo.
- JavaScript, CSS e font passano da ``/v/<versione>/...``. La versione è un'impronta del contenuto
  di tutto il frontend, quindi a ogni aggiornamento cambiano gli URL: i file si possono tenere in
  cache per un anno (``immutable``) e il browser non fa nessuna richiesta per riusarli. Gli import
  relativi dei moduli (``./api.js``) e gli ``url(../fonts/...)`` del CSS restano sotto lo stesso
  prefisso, quindi basta riscrivere i riferimenti di ``index.html``.
- La versione si ricalcola quando cambia un file (data, dimensione, ctime o inode), anche senza
  riavvio; i file sono serviti dalla memoria, quindi il contenuto corrisponde sempre alla versione.
- Una versione diversa da quella corrente (scheda rimasta aperta durante un aggiornamento) riceve i
  file attuali con ``no-cache``: niente contenuto nuovo salvato a lungo sotto un URL vecchio.
"""
from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

log = logging.getLogger("registro.frontend")

ASSET_PREFIX = "/v"
CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
CACHE_REVALIDATE = "no-cache"
_VERSION_RE = re.compile(r"[0-9a-f]{12}")
# href/src relativi di index.html (non assoluti, non ancore, non ?query, non data:/https:)
_RELATIVE_REF_RE = re.compile(r'(?<![\w-])(href|src)="(?![/#?]|[a-zA-Z][a-zA-Z0-9+.-]*:)([^"]+)"')
_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".txt": "text/plain; charset=utf-8",
}


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Confronto debole (RFC 9110): ignora ``W/``, aggiunto per esempio da Cloudflare."""
    if not if_none_match:
        return False
    if if_none_match.strip() == "*":
        return True
    return etag in (t.strip().removeprefix("W/") for t in if_none_match.split(","))


def _etag(data: bytes) -> str:
    return '"' + hashlib.sha256(data).hexdigest()[:32] + '"'


def _skip(rel: str) -> bool:
    """File nascosti e documentazione: né serviti sotto /v/ né contati nella versione."""
    return any(part.startswith(".") for part in rel.split("/")) or rel.endswith(".md")


class Frontend:
    """I file vengono letti una volta per versione e serviti dalla memoria (circa 250 KB):
    il contenuto servito è sempre esattamente quello da cui è stata calcolata la versione."""

    def __init__(self, directory: Path | str):
        self.directory = Path(directory)
        self._signature: tuple | None = None
        self.version = ""
        self._files: dict[str, tuple[bytes, str, str]] = {}  # rel -> (contenuto, tipo, ETag)
        self._index = b""
        self._index_etag = ""

    def _stat_all(self) -> list[tuple[str, Path, tuple]]:
        found = []
        for p in self.directory.rglob("*"):
            rel = p.relative_to(self.directory).as_posix()
            if _skip(rel) or not p.is_file():
                continue
            st = p.stat()
            # ctime e inode: un cambiamento con stessa data e dimensione (cp -p, tar, rsync -t)
            # o un file sostituito con rename vengono comunque notati
            found.append((rel, p, (st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_size)))
        return sorted(found)

    def refresh(self) -> str:
        """Ricalcola versione, file e index.html solo se un file è cambiato. Restituisce la versione.
        Se la lettura fallisce (file in corso di sostituzione) resta la versione precedente."""
        try:
            found = self._stat_all()
            signature = tuple((rel, sig) for rel, _, sig in found)
            if signature == self._signature:
                return self.version
            files: dict[str, tuple[bytes, str, str]] = {}
            digest = hashlib.sha256()
            for rel, path, _ in found:
                data = path.read_bytes()
                digest.update(rel.encode() + b"\0" + data + b"\0")
                ctype = _TYPES.get(Path(rel).suffix.lower()) or mimetypes.guess_type(rel)[0]
                files[rel] = (data, ctype or "application/octet-stream", _etag(data))
            if "index.html" not in files:
                raise FileNotFoundError("index.html mancante")
        except OSError as exc:
            if not self.version:
                raise
            log.warning("frontend: lettura non riuscita (%s), resta la versione %s", exc, self.version)
            return self.version
        version = digest.hexdigest()[:12]
        html = files["index.html"][0].decode("utf-8")
        html = _RELATIVE_REF_RE.sub(
            lambda m: f'{m.group(1)}="{ASSET_PREFIX}/{version}/{m.group(2)}"', html
        )
        body = html.encode("utf-8")
        self._files, self._index, self._index_etag = files, body, _etag(body)
        self.version, self._signature = version, signature
        return version

    async def index(self, request: Request) -> Response:
        self.refresh()
        headers = {"ETag": self._index_etag, "Cache-Control": CACHE_REVALIDATE}
        if etag_matches(request.headers.get("if-none-match"), self._index_etag):
            return Response(status_code=304, headers=headers)
        return Response(self._index, media_type="text/html; charset=utf-8", headers=headers)

    async def asset(self, request: Request) -> Response:
        version = request.path_params["version"]
        if not _VERSION_RE.fullmatch(version):
            raise HTTPException(status_code=404)
        current = self.refresh()
        # solo i file letti in memoria: nessun accesso al disco con il percorso richiesto
        found = self._files.get(request.path_params["path"])
        if found is None:
            raise HTTPException(status_code=404)
        data, ctype, etag = found
        headers = {
            "ETag": etag,
            # una versione diversa (scheda aperta durante un aggiornamento) riceve i file attuali,
            # ma senza cache lunga: mai contenuto nuovo salvato sotto un URL vecchio
            "Cache-Control": CACHE_IMMUTABLE if version == current else CACHE_REVALIDATE,
        }
        if etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(data, media_type=ctype, headers=headers)


def mount_frontend(app: FastAPI, directory: Path | str) -> Frontend:
    """Registra index.html, i file versionati e, come ripiego, i percorsi senza versione."""
    fe = Frontend(directory)
    fe.refresh()
    for path in ("/", "/index.html"):
        app.add_api_route(path, fe.index, methods=["GET", "HEAD"], include_in_schema=False)
    app.add_api_route(
        ASSET_PREFIX + "/{version}/{path:path}", fe.asset, methods=["GET", "HEAD"], include_in_schema=False
    )
    # URL senza versione (vecchi segnalibri, strumenti): sempre ricontrollati (no-cache dal middleware)
    app.mount("/", StaticFiles(directory=directory, html=True), name="frontend")
    return fe
