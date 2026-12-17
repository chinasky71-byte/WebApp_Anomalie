#!/bin/bash
# Come si raggiunge il Registro Anomalie: solo rete locale, DDNS (fase di test) o Cloudflare Tunnel
# (produzione). Si passa da una modalità all'altra senza riscrivere nulla: lo script genera
# /etc/caddy/Caddyfile, imposta l'origine pubblica dell'app e attiva o spegne i servizi giusti.
# Guida completa: deploy/ACCESSO-REMOTO.md
#
#   sudo deploy/accesso-remoto.sh stato
#   sudo deploy/accesso-remoto.sh lan
#   sudo deploy/accesso-remoto.sh ddns NOME.ddns.net [--email tu@esempio.it] [--geo IT | --no-geo]
#   sudo deploy/accesso-remoto.sh ddns-client noip | duckdns | nessuno
#   sudo deploy/accesso-remoto.sh cloudflare registro.tuodominio.it
#   sudo deploy/accesso-remoto.sh applica          (lo usa install.sh: riapplica la scelta salvata)
#
# La scelta resta in /etc/registro-anomalie/accesso.env e sopravvive agli aggiornamenti.
set -euo pipefail

APP=/opt/registro-anomalie
DEP=$APP/deploy
ETC=/etc/registro-anomalie
CONF=$ETC/accesso.env
APPENV=$ETC/registro.env
CF_TOKEN=/etc/cloudflared/registro.token
CF_MIN_VERSION=2025.4.0

die() { echo "ERRORE: $*" >&2; exit 1; }
info() { echo "==> $*"; }

[ "$(id -u)" -eq 0 ] || die "eseguire con sudo"
[ -d "$DEP/caddy" ] || die "repository non trovato in $APP"

# ---------------------------------------------------------------- impostazioni salvate
MODO=lan; HOST_LAN=registro.local; HOST_PUBBLICO=""; ACME_EMAIL=""; GEO=""
leggi_conf() {
  [ -r "$CONF" ] || return 0
  local k v
  while IFS='=' read -r k v; do
    case "$k" in
      MODO|HOST_LAN|HOST_PUBBLICO|ACME_EMAIL|GEO) printf -v "$k" '%s' "$v" ;;
    esac
  done < "$CONF"
}
scrivi_conf() {
  [ -d "$ETC" ] || install -d -m 0700 "$ETC"
  local tmp; tmp=$(mktemp "$ETC/.accesso.XXXXXX")
  cat > "$tmp" <<EOF
# Generato da deploy/accesso-remoto.sh: cambiare con lo script, non a mano.
MODO=$MODO
HOST_LAN=$HOST_LAN
HOST_PUBBLICO=$HOST_PUBBLICO
ACME_EMAIL=$ACME_EMAIL
GEO=$GEO
EOF
  chmod 0644 "$tmp"
  mv -f "$tmp" "$CONF"
}

# ---------------------------------------------------------------- validazione (i valori finiscono
# nel Caddyfile e nei file di configurazione: si accettano solo caratteri sicuri)
nome_valido() {
  local h=${1,,}
  [ ${#h} -le 253 ] || return 1
  [[ "$h" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$ ]]
}
dominio_pubblico_valido() { # almeno un punto, non un IP, non .local
  local h=${1,,}
  nome_valido "$h" && [[ "$h" == *.* ]] && [[ ! "$h" =~ ^[0-9.]+$ ]] && [[ "$h" != *.local ]]
}
email_valida() { [[ "$1" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+$ ]]; }

# ---------------------------------------------------------------- Caddy
genera_caddyfile() {
  local out=$1 acme
  sed "s/@@HOST_LAN@@/$HOST_LAN/" "$DEP/caddy/comune.caddy" "$DEP/caddy/lan.caddy" > "$out"
  case "$MODO" in
    ddns)
      acme=""
      [ -n "$ACME_EMAIL" ] && acme+=$'\t\t\temail '"$ACME_EMAIL"$'\n'
      if [ -n "$GEO" ]; then
        # dall'estero la 443 è chiusa: Let's Encrypt verifica sulla porta 80 (http-01)
        acme+=$'\t\t\tdisable_tlsalpn_challenge'
      else
        # solo la 443 è aperta sul router: si usa tls-alpn-01 e non si tenta la porta 80
        acme+=$'\t\t\tdisable_http_challenge'
      fi
      awk -v host="$HOST_PUBBLICO" -v acme="$acme" '
        /@@ACME_OPZIONI@@/ { print acme; next }
        { gsub(/@@HOST_PUBBLICO@@/, host); print }' "$DEP/caddy/ddns.caddy" >> "$out"
      ;;
    cloudflare)
      cat "$DEP/caddy/cloudflare.caddy" >> "$out"
      ;;
  esac
}

applica_caddy() {
  local tmp
  tmp=$(mktemp /etc/caddy/.Caddyfile.XXXXXX)
  genera_caddyfile "$tmp"
  chmod 0644 "$tmp"
  install -d -o caddy -g caddy /var/log/caddy
  if ! runuser -u caddy -- env HOME=/var/lib/caddy caddy validate --adapter caddyfile --config "$tmp" >/tmp/caddy-validate.log 2>&1; then
    cat /tmp/caddy-validate.log >&2
    rm -f "$tmp"
    die "configurazione di Caddy non valida: nessuna modifica applicata"
  fi
  [ -f /etc/caddy/Caddyfile ] && cp -p /etc/caddy/Caddyfile /etc/caddy/Caddyfile.precedente
  mv -f "$tmp" /etc/caddy/Caddyfile
  systemctl enable caddy >/dev/null 2>&1 || true
  if systemctl is-active --quiet caddy; then systemctl reload caddy; else systemctl restart caddy; fi
}

# ---------------------------------------------------------------- origine pubblica dell'app
# Il controllo dell'header Origin confronta l'origine con l'Host ricevuto; dichiarare l'indirizzo
# pubblico lo mantiene valido anche se un proxy dovesse cambiare l'Host.
imposta_origine() {
  local want="" before after
  [ -n "$HOST_PUBBLICO" ] && [ "$MODO" != lan ] && want="https://$HOST_PUBBLICO"
  touch "$APPENV"; chown registro:registro "$APPENV" 2>/dev/null || true; chmod 0600 "$APPENV"
  before=$(grep '^REGISTRO_ALLOWED_ORIGINS=' "$APPENV" || true)
  sed -i '/^REGISTRO_ALLOWED_ORIGINS=/d; /^# origine pubblica (accesso-remoto.sh)$/d' "$APPENV"
  if [ -n "$want" ]; then
    printf '# origine pubblica (accesso-remoto.sh)\nREGISTRO_ALLOWED_ORIGINS=%s\n' "$want" >> "$APPENV"
  fi
  after=$(grep '^REGISTRO_ALLOWED_ORIGINS=' "$APPENV" || true)
  if [ "$before" != "$after" ] && systemctl is-enabled --quiet registro-anomalie 2>/dev/null; then
    systemctl restart registro-anomalie
  fi
}

# ---------------------------------------------------------------- fail2ban (solo DDNS)
fail2ban_on() {
  info "fail2ban (blocco degli IP dopo troppi accessi falliti)"
  apt-get install -y -qq fail2ban python3-systemd nftables >/dev/null
  install -m 0644 "$DEP/fail2ban/registro-login.conf" /etc/fail2ban/filter.d/registro-login.conf
  install -m 0644 "$DEP/fail2ban/registro-base.local" /etc/fail2ban/jail.d/registro-base.local
  install -m 0644 "$DEP/fail2ban/registro-anomalie.local" /etc/fail2ban/jail.d/registro-anomalie.local
  mkdir -p /etc/systemd/system/fail2ban.service.d
  printf '[Service]\n# tetto di memoria per il Raspberry Pi\nMemoryHigh=120M\nMemoryMax=200M\n' \
    > /etc/systemd/system/fail2ban.service.d/registro.conf
  systemctl daemon-reload
  systemctl enable fail2ban >/dev/null 2>&1
  systemctl restart fail2ban
}
fail2ban_off() {
  if [ -f /etc/fail2ban/jail.d/registro-anomalie.local ]; then
    rm -f /etc/fail2ban/jail.d/registro-anomalie.local
    if systemctl is-active --quiet fail2ban; then systemctl restart fail2ban || true; fi
  fi
}

# ---------------------------------------------------------------- filtro per paese (solo DDNS)
geo_on() {
  info "Filtro per paese: $GEO"
  apt-get install -y -qq nftables curl >/dev/null
  install -m 0644 "$DEP/systemd/registro-geo.service" "$DEP/systemd/registro-geo-aggiorna.service" \
    "$DEP/systemd/registro-geo-aggiorna.timer" /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable registro-geo.service registro-geo-aggiorna.timer >/dev/null 2>&1
  systemctl start registro-geo-aggiorna.timer
  systemctl restart registro-geo.service || echo "ATTENZIONE: filtro per paese non applicato, vedi: journalctl -u registro-geo" >&2
}
geo_off() {
  if [ -f /etc/systemd/system/registro-geo.service ]; then
    systemctl disable --now registro-geo-aggiorna.timer registro-geo.service >/dev/null 2>&1 || true
  fi
  nft delete table inet registro_geo 2>/dev/null || true
}

# ---------------------------------------------------------------- aggiornamento DDNS dal Pi
ddns_client_off() {
  systemctl disable --now registro-ddns.timer >/dev/null 2>&1 || true
}

env_quote() {
  local v=$1
  v=${v//\\/\\\\}; v=${v//\"/\\\"}; v=${v//\`/\\\`}; v=${v//\$/\\\$}
  printf '"%s"' "$v"
}

ddns_client() {
  local servizio=${1:-}
  leggi_conf
  case "$servizio" in
    nessuno)
      ddns_client_off
      rm -f "$ETC/ddns.env"
      echo "Aggiornamento DDNS dal Pi disattivato (lo fa il router)."
      return 0 ;;
    noip|duckdns) ;;
    *) die "uso: $0 ddns-client noip|duckdns|nessuno" ;;
  esac
  [ "$MODO" = ddns ] && [ -n "$HOST_PUBBLICO" ] || die "prima attiva la modalità: $0 ddns NOME.ddns.net"
  local u="" p="" t=""
  if [ "$servizio" = noip ]; then
    read -r -p "No-IP: nome utente (o username della DDNS Key): " u
    read -r -s -p "No-IP: password (o password della DDNS Key): " p; echo
    [ -n "$u" ] && [ -n "$p" ] || die "utente e password obbligatori"
    [[ "$u$p" != *$'\n'* ]] || die "caratteri non validi"
  else
    [[ "$HOST_PUBBLICO" == *.duckdns.org ]] || die "con DuckDNS il nome deve finire in .duckdns.org"
    read -r -s -p "DuckDNS: token (dalla pagina di duckdns.org): " t; echo
    [[ "$t" =~ ^[A-Za-z0-9-]{20,64}$ ]] || die "token DuckDNS non valido"
  fi
  local tmp; tmp=$(mktemp "$ETC/.ddns.XXXXXX")
  {
    echo "DDNS_SERVIZIO=$servizio"
    echo "DDNS_HOST=$HOST_PUBBLICO"
    # systemd EnvironmentFile: tra virgolette, con \ " ` $ protetti dalla barra rovesciata
    [ -n "$u" ] && echo "DDNS_UTENTE=$(env_quote "$u")"
    [ -n "$p" ] && echo "DDNS_PASSWORD=$(env_quote "$p")"
    [ -n "$t" ] && echo "DDNS_TOKEN=$t"
    true
  } > "$tmp"
  chmod 0600 "$tmp"; chown root:root "$tmp"
  mv -f "$tmp" "$ETC/ddns.env"
  install -m 0644 "$DEP/systemd/registro-ddns.service" "$DEP/systemd/registro-ddns.timer" /etc/systemd/system/
  systemctl daemon-reload
  # nuove credenziali: si riparte da zero (via un eventuale blocco per errore e l'ultimo IP)
  rm -f /var/lib/private/registro-ddns/errore /var/lib/private/registro-ddns/ultimo-ip \
        /var/lib/registro-ddns/errore /var/lib/registro-ddns/ultimo-ip 2>/dev/null || true
  systemctl enable --now registro-ddns.timer >/dev/null
  if systemctl start registro-ddns.service; then
    journalctl -u registro-ddns -n 3 --no-pager -o cat || true
  else
    journalctl -u registro-ddns -n 5 --no-pager -o cat >&2 || true
    die "aggiornamento DDNS non riuscito"
  fi
}

# ---------------------------------------------------------------- Cloudflare Tunnel
versione_ok() { # $1 >= $2 ?
  [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]
}

cloudflared_installa() {
  if ! command -v cloudflared >/dev/null 2>&1; then
    info "Installazione di cloudflared (repository ufficiale Cloudflare)"
    install -d -m 0755 /usr/share/keyrings
    curl -fsSL https://pkg.cloudflare.com/cloudflare-main.gpg -o /usr/share/keyrings/cloudflare-main.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] https://pkg.cloudflare.com/cloudflared any main" \
      > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -qq
    apt-get install -y -qq cloudflared >/dev/null
  fi
  local v
  v=$(cloudflared --version 2>/dev/null | grep -oE '[0-9]{4}\.[0-9]+\.[0-9]+' | head -n1)
  if [ -z "$v" ] || ! versione_ok "$v" "$CF_MIN_VERSION"; then
    info "Aggiornamento di cloudflared (trovata ${v:-?}, serve $CF_MIN_VERSION o più recente)"
    apt-get install -y -qq --only-upgrade cloudflared >/dev/null || true
    v=$(cloudflared --version 2>/dev/null | grep -oE '[0-9]{4}\.[0-9]+\.[0-9]+' | head -n1)
    versione_ok "${v:-0}" "$CF_MIN_VERSION" || die "cloudflared $v troppo vecchio"
  fi
  # il pacchetto può installare un proprio servizio «cloudflared»: qui si usa solo registro-cloudflared
  if systemctl list-unit-files cloudflared.service >/dev/null 2>&1 \
     && systemctl is-enabled --quiet cloudflared.service 2>/dev/null; then
    echo "ATTENZIONE: è attivo anche il servizio «cloudflared» (installato a mano?). Lo lascio com'è." >&2
  fi
}

cloudflared_token() {
  install -d -m 0700 /etc/cloudflared
  if [ -s "$CF_TOKEN" ] && [ "${NUOVO_TOKEN:-0}" != 1 ]; then return 0; fi
  echo "Incolla il token del tunnel (Zero Trust > Networks > Tunnels > il tuo tunnel > «Install"
  echo "and run a connector»: è la lunga stringa dopo «service install» oppure «--token»)."
  local t
  read -r -s -p "Token: " t; echo
  t=${t##* }   # se è stato incollato tutto il comando, tiene solo l'ultima parola
  [[ "$t" =~ ^[A-Za-z0-9_=+/-]{50,}$ ]] || die "token non valido"
  ( umask 077; printf '%s' "$t" > "$CF_TOKEN" )
  chown root:root "$CF_TOKEN"; chmod 0600 "$CF_TOKEN"
}

cloudflare_on() {
  cloudflared_installa
  cloudflared_token
  sed "s#@CLOUDFLARED@#$(command -v cloudflared)#" "$DEP/systemd/registro-cloudflared.service" \
    > /etc/systemd/system/registro-cloudflared.service
  chmod 0644 /etc/systemd/system/registro-cloudflared.service
  systemctl daemon-reload
  systemctl enable registro-cloudflared >/dev/null 2>&1
  systemctl restart registro-cloudflared
  sleep 3
  if systemctl is-active --quiet registro-cloudflared; then
    info "Tunnel attivo."
  else
    journalctl -u registro-cloudflared -n 15 --no-pager -o cat >&2 || true
    die "il tunnel non è partito (token errato?). Per reinserirlo: sudo NUOVO_TOKEN=1 $0 cloudflare $HOST_PUBBLICO"
  fi
}
cloudflare_off() {
  if [ -f /etc/systemd/system/registro-cloudflared.service ]; then
    systemctl disable --now registro-cloudflared >/dev/null 2>&1 || true
  fi
}

# ---------------------------------------------------------------- applicazione della modalità
applica() {
  case "$MODO" in
    lan)
      cloudflare_off; ddns_client_off; geo_off; fail2ban_off ;;
    ddns)
      cloudflare_off
      fail2ban_on
      if [ -n "$GEO" ]; then geo_on; else geo_off; fi ;;
    cloudflare)
      ddns_client_off; geo_off; fail2ban_off ;;
    *) die "modalità sconosciuta in $CONF: $MODO" ;;
  esac
  imposta_origine
  info "Caddy (HTTPS)"
  applica_caddy
  # in modalità cloudflare il tunnel parte dopo Caddy, che deve già ascoltare su 127.0.0.1:8080
  [ "$MODO" = cloudflare ] && cloudflare_on
  return 0
}

stato() {
  leggi_conf
  echo "Modalità:        $MODO"
  echo "Rete locale:     https://$HOST_LAN"
  case "$MODO" in
    ddns)
      echo "Da Internet:     https://$HOST_PUBBLICO  (porta 443 inoltrata dal router$([ -n "$GEO" ] && echo ", più la 80 per Let's Encrypt"))"
      echo "Filtro paese:    ${GEO:-nessuno}"
      echo "fail2ban:        $(systemctl is-active fail2ban 2>/dev/null || true)"
      fail2ban-client status registro-login 2>/dev/null | grep -E 'Currently banned|Total banned' || true
      echo "DDNS dal Pi:     $(systemctl is-active registro-ddns.timer 2>/dev/null || true)" ;;
    cloudflare)
      echo "Da Internet:     https://$HOST_PUBBLICO  (Cloudflare Tunnel + Access, nessuna porta aperta)"
      echo "Tunnel:          $(systemctl is-active registro-cloudflared 2>/dev/null || true)" ;;
  esac
  echo "Caddy:           $(systemctl is-active caddy 2>/dev/null || true)"
  echo "Applicazione:    $(systemctl is-active registro-anomalie 2>/dev/null || true)"
}

istruzioni_router() {
  case "$MODO" in
    ddns)
      cat <<EOF

Fatto. Restano i passaggi sul router (dettagli in deploy/ACCESSO-REMOTO.md):
  - inoltra la porta TCP 443 (esterna) verso questo Raspberry Pi, porta 443
$([ -n "$GEO" ] && echo "  - inoltra anche la porta TCP 80 verso il Pi, porta 80 (serve a Let's Encrypt con il filtro per paese)")
  - il nome $HOST_PUBBLICO deve puntare all'IP pubblico dell'ufficio (DDNS nel router, oppure
    sudo $0 ddns-client noip|duckdns)
Poi prova da un telefono in 4G (Wi-Fi spento): https://$HOST_PUBBLICO
Il primo certificato arriva in meno di un minuto: journalctl -u caddy -f
EOF
      ;;
    cloudflare)
      cat <<EOF

Fatto. Controlla nel pannello Cloudflare (dettagli in deploy/ACCESSO-REMOTO.md):
  - Public hostname $HOST_PUBBLICO -> servizio HTTP  127.0.0.1:8080
  - applicazione Access che protegge $HOST_PUBBLICO con l'elenco delle email ammesse
  - sul router: chiudi l'inoltro delle porte 443 e 80 se lo avevi aperto per il DDNS
EOF
      ;;
    lan)
      echo; echo "Fatto. Sul router chiudi gli eventuali inoltri delle porte 443 e 80 verso il Pi." ;;
  esac
}

# ---------------------------------------------------------------- comandi
CMD=${1:-}; shift || true
case "$CMD" in
  stato) stato ;;
  applica)
    leggi_conf
    [ -n "${1:-}" ] && { nome_valido "$1" || die "nome per la rete locale non valido: $1"; HOST_LAN=${1,,}; }
    scrivi_conf
    applica ;;
  lan)
    leggi_conf
    MODO=lan
    scrivi_conf; applica; istruzioni_router ;;
  ddns)
    leggi_conf
    h=${1:-}; shift || true
    dominio_pubblico_valido "$h" || die "uso: $0 ddns NOME.ddns.net [--email ...] [--geo IT|--no-geo]"
    [ "${h,,}" != "${HOST_LAN,,}" ] || die "il nome pubblico deve essere diverso da quello di rete locale"
    [ "$MODO" = ddns ] || GEO=IT   # alla prima attivazione il filtro Italia è acceso
    while [ $# -gt 0 ]; do
      case "$1" in
        --email) email_valida "${2:-}" || die "email non valida"; ACME_EMAIL=$2; shift 2 ;;
        --geo) [[ "${2:-}" =~ ^[A-Za-z]{2}(,[A-Za-z]{2})*$ ]] || die "paesi: codici di 2 lettere, es. IT oppure IT,SM"
               GEO=${2^^}; shift 2 ;;
        --no-geo) GEO=""; shift ;;
        *) die "opzione sconosciuta: $1" ;;
      esac
    done
    MODO=ddns; HOST_PUBBLICO=${h,,}
    scrivi_conf; applica; istruzioni_router ;;
  ddns-client) ddns_client "${1:-}" ;;
  cloudflare)
    leggi_conf
    h=${1:-}
    dominio_pubblico_valido "$h" || die "uso: $0 cloudflare registro.tuodominio.it"
    [ "${h,,}" != "${HOST_LAN,,}" ] || die "il nome pubblico deve essere diverso da quello di rete locale"
    MODO=cloudflare; HOST_PUBBLICO=${h,,}
    scrivi_conf; applica; istruzioni_router ;;
  *)
    sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'
    exit 2 ;;
esac
