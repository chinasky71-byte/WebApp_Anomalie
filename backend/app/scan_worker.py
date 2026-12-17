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

MEM_LIMIT = 700 * 1024 * 1024   # spazio di indirizzamento (PDFium riserva memoria virtuale)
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


def main() -> int:
    _limits()
    from . import scansioni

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
