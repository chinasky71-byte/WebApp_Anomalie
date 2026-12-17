"""Processo separato che comprime una scansione (vedi app.scansioni).

Avviato da app.allegati per ogni file caricato, con un ambiente vuoto (nessuna chiave del
database) e con tetti di memoria e CPU: un file malformato o enorme non può bloccare né
far crescere il server, e la memoria usata per decodificare le immagini torna al sistema
appena il processo termina.

Protocollo: stdin = byte del file; stdout = una riga JSON e poi i JPEG delle pagine uno
dopo l'altro, con le lunghezze indicate nella riga JSON.
"""
from __future__ import annotations

import json
import resource
import sys

MEM_LIMIT = 420 * 1024 * 1024   # spazio di indirizzamento: ben sotto il MemoryMax del servizio (600 MB)
CPU_LIMIT = 90                  # secondi di CPU


def _limits() -> None:
    for res, val in ((resource.RLIMIT_AS, MEM_LIMIT), (resource.RLIMIT_CPU, CPU_LIMIT),
                     (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0)):
        try:
            soft, hard = resource.getrlimit(res)
            if hard != resource.RLIM_INFINITY:
                val = min(val, hard)
            resource.setrlimit(res, (val, hard))
        except (ValueError, OSError):
            pass


def _oom_first() -> None:
    """Se la memoria del servizio finisce, il kernel uccide questo processo e non il server."""
    try:
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
    except OSError:
        pass


def _landlock() -> str:
    """Nessun accesso a file (chiave del database, database, /proc del server) dopo aver
    caricato le librerie: un difetto in un decodificatore non porta fuori da qui.

    Landlock (Linux ≥ 5.13); se il kernel non lo offre si prosegue con i soli limiti di risorse.
    """
    import ctypes
    import os

    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    SYS_create, SYS_restrict = 444, 446  # uguali su x86_64 e aarch64
    abi = libc.syscall(SYS_create, None, ctypes.c_size_t(0), ctypes.c_uint32(1))  # versione ABI
    if abi < 1:
        return "landlock non disponibile"
    fs = (1 << 13) - 1 if abi < 2 else (1 << 14) - 1   # tutti i diritti sui file noti all'ABI
    if abi >= 3:
        fs |= 1 << 14                                    # TRUNCATE
    net = (1 << 2) - 1 if abi >= 4 else 0                # bind/connect TCP

    class Attr(ctypes.Structure):
        _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64)]

    attr = Attr(fs, net)
    size = ctypes.sizeof(Attr) if abi >= 4 else ctypes.sizeof(ctypes.c_uint64)
    fd = libc.syscall(SYS_create, ctypes.byref(attr), ctypes.c_size_t(size), ctypes.c_uint32(0))
    if fd < 0:
        return "landlock non disponibile"
    try:
        PR_SET_NO_NEW_PRIVS = 38
        libc.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)
        if libc.syscall(SYS_restrict, ctypes.c_int(fd), ctypes.c_uint32(0)) != 0:
            return "landlock non applicato"
    finally:
        os.close(fd)
    return "ok"


def _preload() -> None:
    """Carica prima della chiusura dei file tutto ciò che servirà (moduli e librerie)."""
    from PIL import Image, ImageChops, ImageFilter, ImageMath, ImageOps  # noqa: F401

    Image.init()
    import pypdfium2  # noqa: F401
    try:
        from pillow_heif import register_heif_opener

        register_heif_opener()
    except ImportError:
        pass


def main() -> int:
    _limits()
    _oom_first()
    from . import scansioni

    _preload()
    try:
        _landlock()
    except Exception:  # noqa: BLE001 - è una protezione in più, non deve impedire il lavoro
        pass

    data = sys.stdin.buffer.read(scansioni.MAX_UPLOAD_BYTES + 1)
    out = sys.stdout.buffer
    try:
        tipo, pagine = scansioni.elabora(data)
    except scansioni.ScanError as exc:
        out.write(json.dumps({"error": str(exc)}).encode() + b"\n")
        return 0
    except MemoryError:
        out.write(json.dumps({"error": "File troppo pesante da elaborare: riducilo o dividilo"}).encode() + b"\n")
        return 0
    head = {"tipo": tipo, "pagine": [
        {"w": p.larghezza, "h": p.altezza, "colore": p.colore, "len": len(p.jpeg)} for p in pagine]}
    out.write(json.dumps(head).encode() + b"\n")
    for p in pagine:
        out.write(p.jpeg)
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
