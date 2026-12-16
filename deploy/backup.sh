#!/bin/sh
# Backup del Registro Anomalie: copia cifrata e verificata in REGISTRO_BACKUP_DIR (rotazione
# REGISTRO_BACKUP_KEEP copie) e, se configurata, una seconda copia in REGISTRO_BACKUP_COPY_DIR
# (es. una chiavetta USB montata in /media/backup). La chiave NON viene mai copiata.
set -eu
APP=/opt/registro-anomalie
DIR="${REGISTRO_BACKUP_DIR:-/var/lib/registro-anomalie/backup}"
KEEP="${REGISTRO_BACKUP_KEEP:-30}"
cd "$APP/backend"
OUT=$("$APP/.venv/bin/python" -m app.cli backup "$DIR" --keep "$KEEP")
echo "$OUT"
LAST=$(ls -1t "$DIR"/registro-*.db | head -n 1)
C="${REGISTRO_BACKUP_COPY_DIR:-}"
if [ -n "$C" ]; then
  # deve essere davvero la chiavetta montata, non la cartella vuota sulla scheda SD
  if ! mountpoint -q "$C" || [ ! -w "$C" ]; then
    echo "ATTENZIONE: $C non disponibile (chiavetta non inserita o non montata): fatta solo la copia locale" >&2
    exit 2
  fi
  NAME=$(basename "$LAST")
  if cp "$LAST" "$C/.tmp-$NAME" && sync && "$APP/.venv/bin/python" -m app.cli check "$C/.tmp-$NAME" >/dev/null \
     && mv "$C/.tmp-$NAME" "$C/$NAME"; then
    echo "Copia verificata anche in $C/$NAME"
    # sulla chiavetta si tengono le stesse N copie più recenti (solo dopo una copia riuscita)
    ls -1t "$C"/registro-*.db 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
  else
    rm -f "$C/.tmp-$NAME"
    echo "ERRORE: copia sulla chiavetta non riuscita (piena o danneggiata?)" >&2
    exit 3
  fi
fi
