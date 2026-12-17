"""Scansioni del campo «Allegato PTF»: caricamento, compressione, lettura.

* Il file arriva come corpo grezzo della richiesta (niente multipart: nessun file temporaneo
  in chiaro sul disco), al massimo 20 MB, e viene compresso in un processo separato
  (app.scan_worker) con tetti di memoria e CPU, un file alla volta.
* Nel database cifrato finiscono solo le pagine JPEG già compresse; l'originale non si tiene.
* Un allegato si collega a una riga del registro salvando la riga con ``allegato_id``; più
  righe dello stesso documento possono condividere lo stesso allegato.
* Gli allegati caricati ma mai collegati a una riga (o sostituiti) si cancellano dopo un giorno.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

from . import audit
from .db import Connection, Database, utcnow
from .deps import CurrentUser, client_ip, current_user, get_db
from .scansioni import MAX_UPLOAD_BYTES

router = APIRouter(prefix="/api/allegati", tags=["allegati"])

APP_ROOT = Path(__file__).resolve().parent.parent
WORKER_TIMEOUT = 120
ORPHAN_HOURS = 24
MAX_UPLOADS_PER_HOUR = 120
# una sola compressione alla volta: sul Raspberry Pi CPU e memoria sono poche
_worker_slot = threading.Semaphore(1)
# caricamenti in corso o in attesa (ognuno tiene il file in memoria): pochi, e uno per utente.
# Contatori toccati solo dal ciclo eventi (un worker Uvicorn), quindi senza lock.
MAX_IN_CODA = 3
_in_coda = 0
_utenti_attivi: set[int] = set()
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
IMG_CSP = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"


class ScanFailed(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def clean_name(raw: str | None) -> str:
    """Nome del file per la visualizzazione: senza percorso né caratteri di controllo."""
    s = unicodedata.normalize("NFC", raw or "")
    s = s.replace("\\", "/").rsplit("/", 1)[-1]
    s = _CONTROL.sub("", s).strip()
    if len(s) > 120:
        stem, dot, ext = s.rpartition(".")
        s = (stem[: 115 - len(ext)] + "…." + ext) if dot and len(ext) <= 5 else s[:119] + "…"
    return s or "scansione"


def run_worker(data: bytes | bytearray) -> tuple[str, list[dict[str, Any]]]:
    """Comprime il file nel processo separato. Restituisce (tipo, pagine con il JPEG)."""
    if not _worker_slot.acquire(timeout=WORKER_TIMEOUT):
        raise ScanFailed(503, "Server occupato con un altro allegato: riprova tra qualche secondo")
    try:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "OMP_NUM_THREADS": "1"}
        try:
            proc = subprocess.run(
                [sys.executable, "-E", "-s", "-m", "app.scan_worker"],
                input=data, capture_output=True, timeout=WORKER_TIMEOUT, cwd=str(APP_ROOT), env=env,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise ScanFailed(422, "Elaborazione troppo lunga: il file è troppo pesante, riducilo o dividilo") from None
    finally:
        _worker_slot.release()
    out = proc.stdout
    nl = out.find(b"\n")
    if proc.returncode != 0 or nl < 0:
        raise ScanFailed(422, "File non elaborabile: controlla che sia una scansione JPG, PNG, HEIC o PDF valida")
    try:
        head = json.loads(out[:nl])
    except ValueError:
        raise ScanFailed(500, "Errore interno nell'elaborazione del file") from None
    if "error" in head:
        raise ScanFailed(422, head["error"])
    pos = nl + 1
    pagine = []
    for p in head["pagine"]:
        jpeg = out[pos: pos + p["len"]]
        if len(jpeg) != p["len"] or not jpeg.startswith(b"\xff\xd8\xff"):
            raise ScanFailed(500, "Errore interno nell'elaborazione del file")
        pos += p["len"]
        pagine.append({"w": p["w"], "h": p["h"], "colore": bool(p["colore"]), "jpeg": jpeg})
    if not pagine:
        raise ScanFailed(422, "Il file non contiene pagine")
    return head["tipo"], pagine


# ------------------------------------------------------------------ accesso e dati


def visible(conn: Connection, user: CurrentUser, allegato_id: int) -> bool:
    """L'amministratore vede tutto; l'operatore i propri caricamenti e gli allegati delle sue righe."""
    row = conn.execute("SELECT created_by FROM allegati WHERE id = ?", (allegato_id,)).fetchone()
    if row is None:
        return False
    if user.is_admin or row["created_by"] == user.id:
        return True
    return conn.execute(
        "SELECT 1 FROM anomalie WHERE (allegato_id = ? OR r_allegato_id = ?) AND created_by = ?"
        " AND deleted_at IS NULL LIMIT 1", (allegato_id, allegato_id, user.id)).fetchone() is not None


def meta(conn: Connection, allegato_id: int) -> dict[str, Any] | None:
    a = conn.execute("SELECT * FROM allegati WHERE id = ?", (allegato_id,)).fetchone()
    if a is None:
        return None
    pages = conn.execute(
        "SELECT n, larghezza, altezza, colore, length(jpeg) AS bytes FROM allegati_pagine"
        " WHERE allegato_id = ? ORDER BY n", (allegato_id,)).fetchall()
    return {
        "id": a["id"], "nome": a["nome"], "tipo": a["tipo"], "pagine": a["pagine"],
        "bytes_originale": a["bytes_originale"], "bytes": a["bytes_salvati"], "created_at": a["created_at"],
        "pagine_info": [{"n": p["n"], "w": p["larghezza"], "h": p["altezza"], "colore": bool(p["colore"]),
                         "bytes": p["bytes"]} for p in pages],
    }


def delete_orphans(conn: Connection) -> int:
    """Cancella gli allegati non collegati a nessuna riga, caricati da più di un giorno."""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=ORPHAN_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cur = conn.execute(
        "DELETE FROM allegati WHERE created_at < ?"
        " AND NOT EXISTS (SELECT 1 FROM anomalie a WHERE a.allegato_id = allegati.id"
        " OR a.r_allegato_id = allegati.id)", (cutoff,))
    return cur.rowcount or 0


def pages_of(conn: Connection, allegato_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT n, larghezza, altezza, jpeg FROM allegati_pagine WHERE allegato_id = ? ORDER BY n",
        (allegato_id,)).fetchall()
    return [{"n": r["n"], "w": r["larghezza"], "h": r["altezza"], "jpeg": bytes(r["jpeg"])} for r in rows]


# ------------------------------------------------------------------ rotte


async def _read_body(request: Request) -> bytearray:
    declared = request.headers.get("content-length")
    if declared is not None:
        try:
            if int(declared) > MAX_UPLOAD_BYTES:
                raise HTTPException(413,
                                    detail=f"File troppo grande: al massimo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
        except ValueError:
            raise HTTPException(400, detail="Content-Length non valido") from None
    buf = bytearray()
    async for chunk in request.stream():
        buf += chunk
        if len(buf) > MAX_UPLOAD_BYTES:
            raise HTTPException(413,
                                detail=f"File troppo grande: al massimo {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    if not buf:
        raise HTTPException(422, detail="File vuoto")
    return buf  # niente copia: un file da 20 MB resta in memoria una volta sola


def _store(db: Database, user: CurrentUser, nome: str, data: bytearray, ip: str) -> dict[str, Any]:
    since = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.read() as conn:
        n = conn.execute("SELECT count(*) FROM allegati WHERE created_by = ? AND created_at >= ?",
                         (user.id, since)).fetchone()[0]
    if n >= MAX_UPLOADS_PER_HOUR:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail="Troppi allegati caricati nell'ultima ora: riprova più tardi")
    try:
        tipo, pagine = run_worker(data)
    except ScanFailed as exc:
        raise HTTPException(exc.status_code, detail=exc.message) from None
    total = sum(len(p["jpeg"]) for p in pagine)
    with db.tx() as conn:
        delete_orphans(conn)
        cur = conn.execute(
            "INSERT INTO allegati (created_by, created_at, nome, tipo, bytes_originale, bytes_salvati, pagine, sha256)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (user.id, utcnow(), nome, tipo, len(data), total, len(pagine), hashlib.sha256(data).hexdigest()))
        aid = cur.lastrowid
        for i, p in enumerate(pagine, start=1):
            conn.execute(
                "INSERT INTO allegati_pagine (allegato_id, n, larghezza, altezza, colore, jpeg) VALUES (?, ?, ?, ?, ?, ?)",
                (aid, i, p["w"], p["h"], int(p["colore"]), p["jpeg"]))
        out = meta(conn, aid)
        audit.log(conn, "allegato_caricato", user_id=user.id, username=user.username, entity="allegati",
                  entity_id=aid, after={"nome": nome, "tipo": tipo, "pagine": len(pagine),
                                        "bytes_originale": len(data), "bytes": total}, ip=ip)
    return out


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload(request: Request, nome: Optional[str] = Query(None, max_length=500),
                 user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    """Carica una scansione (corpo della richiesta = il file). Risponde con pagine e pesi."""
    if not user.is_admin and not user.scansioni:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            detail="Caricamento delle scansioni non abilitato per il tuo utente: chiedi all'amministratore")
    global _in_coda
    if user.id in _utenti_attivi:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="Attendi che finisca il caricamento precedente")
    if _in_coda >= MAX_IN_CODA:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Server occupato con altri allegati: riprova tra qualche secondo")
    _in_coda += 1
    _utenti_attivi.add(user.id)
    try:
        data = await _read_body(request)
        return await run_in_threadpool(_store, db, user, clean_name(nome), data, client_ip(request))
    finally:
        _in_coda -= 1
        _utenti_attivi.discard(user.id)


@router.get("/{allegato_id}")
def get_meta(allegato_id: int, user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.read() as conn:
        if not visible(conn, user, allegato_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Allegato non trovato")
        return meta(conn, allegato_id)


@router.get("/{allegato_id}/pagine/{n}.jpg")
def get_page(allegato_id: int, n: int, user: CurrentUser = Depends(current_user), db=Depends(get_db)):
    with db.read() as conn:
        if not visible(conn, user, allegato_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Allegato non trovato")
        row = conn.execute("SELECT jpeg FROM allegati_pagine WHERE allegato_id = ? AND n = ?",
                           (allegato_id, n)).fetchone()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Pagina non trovata")
    return Response(bytes(row["jpeg"]), media_type="image/jpeg", headers={
        "Content-Disposition": f'inline; filename="allegato-{allegato_id}-pagina-{n}.jpg"',
        "Content-Security-Policy": IMG_CSP})
