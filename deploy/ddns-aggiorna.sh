#!/bin/bash
# Aggiorna il nome DDNS con l'IP pubblico attuale dell'ufficio (modalità DDNS).
# Serve solo se il router NON sa aggiornare il DDNS da solo (prima scelta: impostarlo nel router).
#
# Lanciato ogni 5 minuti da registro-ddns.timer, come utente senza privilegi. Impostazioni in
# /etc/registro-anomalie/ddns.env (permessi 0600, scritto da «accesso-remoto.sh ddns-client»):
#   DDNS_SERVIZIO=noip | duckdns
#   DDNS_HOST=registro-xyz.ddns.net         (DuckDNS: registro-xyz.duckdns.org)
#   DDNS_UTENTE=... DDNS_PASSWORD=...       (No-IP: utente e password, o meglio una «DDNS Key»)
#   DDNS_TOKEN=...                          (DuckDNS)
# Contatta il servizio solo quando l'IP cambia (No-IP considera abuso gli aggiornamenti inutili).
# Dopo un errore definitivo (credenziali, nome inesistente) si ferma finché non lo si riconfigura.
set -euo pipefail
DDNS_HOST=${DDNS_HOST:-}

STATE=${STATE_DIRECTORY:-/var/lib/registro-ddns}
UA="RegistroAnomalie ddns-aggiorna.sh/1.0"

# stringa per il file di configurazione di curl (letto da stdin: segreti mai sulla riga di comando)
q() { local s=${1//\\/\\\\}; s=${s//\"/\\\"}; printf '"%s"' "$s"; }

if [ -e "$STATE/errore" ]; then
  echo "Aggiornamento sospeso dopo un errore definitivo: $(cat "$STATE/errore")"
  echo "Correggi con: sudo /opt/registro-anomalie/deploy/accesso-remoto.sh ddns-client ..."
  exit 0
fi

IP=$(curl -4 -fsS --max-time 20 https://api.ipify.org || true)
if ! [[ "$IP" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  echo "IP pubblico non rilevato (rete assente?): riprovo al prossimo giro" >&2
  exit 1
fi

ULTIMO=$(cat "$STATE/ultimo-ip" 2>/dev/null || true)
if [ "$IP" = "$ULTIMO" ]; then exit 0; fi

case "${DDNS_SERVIZIO:-}" in
  noip)
    RISP=$( { echo "url = $(q "https://dynupdate.no-ip.com/nic/update?hostname=${DDNS_HOST:-}&myip=${IP}")"
              echo "user = $(q "${DDNS_UTENTE:-}:${DDNS_PASSWORD:-}")"
              echo "user-agent = $(q "$UA")"; } | curl -sS --max-time 30 -K - || true)
    case "$RISP" in
      good*|nochg*) ;;
      nohost*|badauth*|badagent*|!donator*|abuse*)
        echo "$(date -Is) No-IP: $RISP" > "$STATE/errore"
        echo "No-IP ha rifiutato l'aggiornamento: $RISP" >&2; exit 1;;
      *) echo "No-IP non disponibile (${RISP:-nessuna risposta}): riprovo più tardi" >&2; exit 1;;
    esac
    ;;
  duckdns)
    SUB=${DDNS_HOST%.duckdns.org}
    RISP=$( { echo "url = $(q "https://www.duckdns.org/update?domains=${SUB}&token=${DDNS_TOKEN:-}&ip=${IP}")"
              echo "user-agent = $(q "$UA")"; } | curl -sS --max-time 30 -K - || true)
    case "$RISP" in
      OK*) ;;
      KO*) echo "$(date -Is) DuckDNS: KO (token o sottodominio errati)" > "$STATE/errore"
           echo "DuckDNS ha rifiutato l'aggiornamento (token o sottodominio errati)" >&2; exit 1;;
      *) echo "DuckDNS non disponibile: riprovo più tardi" >&2; exit 1;;
    esac
    ;;
  *)
    echo "DDNS_SERVIZIO non impostato in /etc/registro-anomalie/ddns.env" >&2; exit 1;;
esac

echo "$IP" > "$STATE/ultimo-ip"
echo "DDNS aggiornato: ${DDNS_HOST} -> $IP"
