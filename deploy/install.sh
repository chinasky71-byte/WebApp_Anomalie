#!/bin/bash
# Installazione / aggiornamento del Registro Anomalie su Raspberry Pi OS 64 bit (Bookworm).
#
#   sudo git clone https://github.com/chinasky71-byte/webapp_anomalie /opt/registro-anomalie
#   sudo /opt/registro-anomalie/deploy/install.sh registro.local
#
# Si può rilanciare dopo ogni «git pull»: non tocca la chiave né i dati, aggiorna le dipendenze,
# applica le migrazioni del database e riavvia il servizio.
set -euo pipefail

# nome in rete locale: argomento, altrimenti quello già salvato, altrimenti registro.local
SAVED_HOST=$(sed -n 's/^HOST_LAN=//p' /etc/registro-anomalie/accesso.env 2>/dev/null | tail -n1 || true)
# installazioni precedenti: il nome stava in /etc/default/caddy
[ -n "$SAVED_HOST" ] || SAVED_HOST=$(sed -n 's/^REGISTRO_HOST=//p' /etc/default/caddy 2>/dev/null | tail -n1 || true)
HOST="${1:-${SAVED_HOST:-${REGISTRO_HOST:-registro.local}}}"
APP=/opt/registro-anomalie
DATA=/var/lib/registro-anomalie
ETC=/etc/registro-anomalie
USER_=registro

if [ "$(id -u)" -ne 0 ]; then echo "Eseguire con sudo" >&2; exit 1; fi
SRC="$(cd "$(dirname "$0")/.." && pwd)"
if [ "$SRC" != "$APP" ]; then
  echo "Il repository deve trovarsi in $APP (ora è in $SRC)." >&2
  echo "  sudo git clone https://github.com/chinasky71-byte/webapp_anomalie $APP" >&2
  exit 1
fi
ARCH=$(uname -m)
if [ "$ARCH" != "aarch64" ] && [ "$ARCH" != "x86_64" ]; then
  echo "Serve un sistema a 64 bit (aarch64): trovato $ARCH. Installare Raspberry Pi OS 64 bit." >&2
  exit 1
fi

echo "==> Pacchetti di sistema"
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip caddy curl nftables >/dev/null
PY=$(command -v python3)
"$PY" -c 'import sys; assert sys.version_info >= (3, 11), sys.version' \
  || { echo "Serve Python 3.11 o più recente" >&2; exit 1; }

echo "==> Utente di servizio «$USER_»"
if ! id "$USER_" >/dev/null 2>&1; then
  useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin "$USER_"
fi
install -d -m 0700 -o "$USER_" -g "$USER_" "$DATA" "$DATA/backup"
install -d -m 0700 -o "$USER_" -g "$USER_" "$ETC"

echo "==> Chiave del database"
if [ ! -s "$ETC/db.key" ]; then
  ( umask 077; "$PY" -c 'import secrets; print(secrets.token_hex(32))' > "$ETC/db.key" )
  NEWKEY=1
  if [ -s "$DATA/registro.db" ]; then
    echo "ATTENZIONE: esiste già un database ma non la sua chiave: con una chiave nuova non si apre." >&2
    echo "Rimetti la chiave originale in $ETC/db.key (vedi deploy/README.md, Ripristino) e rilancia." >&2
    rm -f "$ETC/db.key"
    exit 1
  fi
fi
chown "$USER_:$USER_" "$ETC/db.key"
chmod 0400 "$ETC/db.key"

echo "==> Ambiente Python (può richiedere qualche minuto la prima volta)"
if [ ! -x "$APP/.venv/bin/python" ]; then "$PY" -m venv "$APP/.venv"; fi
"$APP/.venv/bin/pip" install -q --upgrade pip
"$APP/.venv/bin/pip" install -q -r "$APP/backend/requirements.txt"
chown -R root:root "$APP"
# il codice e l'ambiente Python devono essere leggibili dall'utente di servizio
chmod -R u=rwX,go=rX "$APP"
chmod 0755 "$APP"/deploy/*.sh

echo "==> Comando di amministrazione /usr/local/bin/registro-cli"
cat > /usr/local/bin/registro-cli <<CLI
#!/bin/sh
# Esegue i comandi di app.cli come utente $USER_ (es. registro-cli create-admin admin)
cd $APP/backend && exec runuser -u $USER_ -- env \\
  REGISTRO_DB_PATH=$DATA/registro.db REGISTRO_DB_KEY_FILE=$ETC/db.key \\
  $APP/.venv/bin/python -m app.cli "\$@"
CLI
chmod 0755 /usr/local/bin/registro-cli

echo "==> Database (migrazioni)"
registro-cli migrate

echo "==> Servizi systemd"
install -m 0644 "$APP/deploy/systemd/registro-anomalie.service" /etc/systemd/system/
install -m 0644 "$APP/deploy/systemd/registro-backup.service" /etc/systemd/system/
install -m 0644 "$APP/deploy/systemd/registro-backup.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now registro-anomalie.service registro-backup.timer >/dev/null
systemctl restart registro-anomalie.service

echo "==> HTTPS per https://$HOST e accesso da Internet (deploy/ACCESSO-REMOTO.md)"
# Il Caddyfile lo genera accesso-remoto.sh secondo la modalità salvata (rete locale, DDNS o
# Cloudflare Tunnel): un aggiornamento non cambia la modalità scelta.
# il vecchio drop-in passava REGISTRO_HOST a Caddy: il Caddyfile generato non ne ha più bisogno
if [ -f /etc/systemd/system/caddy.service.d/registro.conf ]; then
  rm -f /etc/systemd/system/caddy.service.d/registro.conf
  systemctl daemon-reload
fi
"$APP/deploy/accesso-remoto.sh" applica "$HOST"

OK=0
for _ in $(seq 1 40); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then OK=1; break; fi
  sleep 1
done
if [ "$OK" = 1 ]; then
  echo "==> Servizio attivo."
else
  echo "ATTENZIONE: il servizio non risponde. Controlla: journalctl -u registro-anomalie -n 50" >&2
fi

cat <<FINE

Fatto. Prossimi passi:
  1. Crea l'amministratore (solo la prima volta):   sudo registro-cli create-admin admin --display-name "Nome Cognome"
  2. Apri dai PC dell'ufficio:                       https://$HOST
     (in rete locale: installa sui PC il certificato radice di Caddy, vedi deploy/README.md)
FINE
if [ "${NEWKEY:-0}" = 1 ]; then
  cat <<KEY

  !!! È stata creata una NUOVA chiave del database: $ETC/db.key
  !!! Senza questa chiave i dati e i backup sono illeggibili. Copiala SUBITO su una chiavetta USB
  !!! da custodire separata dal Raspberry Pi (istruzioni in deploy/README.md, «La chiave»).
  !!! Se stai RIPRISTINANDO un'installazione, fermati: questa NON è la chiave dei tuoi backup.
KEY
fi
