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
if [ -n "${REGISTRO_BACKUP_COPY_DIR:-}" ]; then
  if [ -d "$REGISTRO_BACKUP_COPY_DIR" ] && [ -w "$REGISTRO_BACKUP_COPY_DIR" ]; then
    cp "$LAST" "$REGISTRO_BACKUP_COPY_DIR/" && echo "Copia anche in $REGISTRO_BACKUP_COPY_DIR"
    # sulla copia esterna si tengono le stesse N copie più recenti
    ls -1t "$REGISTRO_BACKUP_COPY_DIR"/registro-*.db 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
  else
    echo "ATTENZIONE: $REGISTRO_BACKUP_COPY_DIR non disponibile (chiavetta non inserita?)" >&2
    exit 2
  fi
fi
