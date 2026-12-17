#!/bin/bash
# Filtro per paese sulla porta 443 (modalità DDNS): da Internet entrano solo gli IP dei paesi scelti
# (predefinito: Italia). La rete locale non è mai filtrata. Usa nftables, nessun servizio in più.
#
#   geo-filtro.sh avvio      applica l'ultimo elenco salvato, poi prova ad aggiornarlo (all'avvio)
#   geo-filtro.sh aggiorna   scarica gli elenchi aggiornati e li applica (timer settimanale)
#   geo-filtro.sh applica    riapplica dagli elenchi salvati (scarica solo quelli mancanti)
#   geo-filtro.sh rimuovi    toglie il filtro
#   geo-filtro.sh stato      mostra paesi e numero di reti consentite
#
# I paesi arrivano da /etc/registro-anomalie/accesso.env (GEO=IT oppure GEO=IT,SM).
# Elenchi: ipdeny.com (aggregati IPv4 e IPv6), conservati in /var/cache/registro-geo.
# Se un elenco non si scarica si continua con quello salvato; se non ce n'è nessuno il filtro
# NON viene applicato (meglio aperto con fail2ban che chiuso per tutti) e il log lo segnala.
set -euo pipefail

CONF=/etc/registro-anomalie/accesso.env
CACHE=/var/cache/registro-geo
TABLE="inet registro_geo"
PORTA=443
LAN4="127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16"
LAN6="::1, fc00::/7, fe80::/10"

if [ "$(id -u)" -ne 0 ]; then echo "Eseguire con sudo" >&2; exit 1; fi

paesi() {
  local v=""
  if [ -r "$CONF" ]; then v=$(sed -n 's/^GEO=//p' "$CONF" | tail -n1); fi
  if ! [[ "$v" =~ ^[A-Z]{2}(,[A-Z]{2})*$ ]]; then return 1; fi
  echo "$v" | tr 'A-Z,' 'a-z '
}

# Scarica un elenco e lo accetta solo se ogni riga è una rete valida e sono abbastanza
scarica() { # url destinazione famiglia(4|6) minimo
  local url=$1 dest=$2 fam=$3 min=$4 tmp re
  tmp=$(mktemp)
  if [ "$fam" = 4 ]; then re='^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$'; else re='^[0-9a-fA-F:]+/[0-9]{1,3}$'; fi
  if curl -fsS --max-time 60 --retry 2 -o "$tmp" "$url" \
     && ! grep -qvE "$re" "$tmp" && [ "$(wc -l < "$tmp")" -ge "$min" ]; then
    install -m 0644 "$tmp" "$dest"
    rm -f "$tmp"
    return 0
  fi
  rm -f "$tmp"
  echo "Elenco non aggiornato: $url" >&2
  return 1
}

aggiorna_elenchi() {
  local p
  install -d -m 0755 "$CACHE"
  for p in $(paesi); do
    scarica "https://www.ipdeny.com/ipblocks/data/aggregated/$p-aggregated.zone" "$CACHE/$p.v4" 4 10 || true
    scarica "https://www.ipdeny.com/ipv6/ipaddresses/aggregated/$p-aggregated.zone" "$CACHE/$p.v6" 6 1 || true
  done
}

elementi() { # famiglia -> elenco separato da virgole (vuoto se nessun elenco)
  local p f out=""
  for p in $(paesi); do
    f="$CACHE/$p.v$1"
    if [ -s "$f" ]; then out+=$(paste -sd, "$f"),; fi
  done
  echo "${out%,}"
}

applica() {
  local p e4 e6 file
  for p in $(paesi); do
    if [ ! -s "$CACHE/$p.v4" ]; then
      echo "ATTENZIONE: manca l'elenco IPv4 per «$p»: filtro per paese NON applicato." >&2
      rimuovi
      return 1
    fi
  done
  e4=$(elementi 4)
  e6=$(elementi 6)
  file=$(mktemp)
  {
    # creare, svuotare e ricreare la tabella in un'unica transazione: nessun istante senza filtro
    echo "table $TABLE"
    echo "delete table $TABLE"
    echo "table $TABLE {"
    echo "  set consentiti4 { type ipv4_addr; flags interval; auto-merge;"
    echo "    elements = { $e4 } }"
    echo "  set consentiti6 { type ipv6_addr; flags interval; auto-merge;"
    if [ -n "$e6" ]; then echo "    elements = { $e6 }"; fi
    echo "  }"
    echo "  chain input {"
    echo "    type filter hook input priority filter - 10; policy accept;"
    echo "    meta l4proto { tcp, udp } th dport $PORTA jump paese"
    echo "  }"
    echo "  chain paese {"
    echo "    ip saddr { $LAN4 } accept"
    echo "    ip6 saddr { $LAN6 } accept"
    echo "    ip saddr @consentiti4 accept"
    echo "    ip6 saddr @consentiti6 accept"
    echo "    counter drop"
    echo "  }"
    echo "}"
  } > "$file"
  if ! nft -f "$file"; then
    rm -f "$file"
    echo "ERRORE: nftables ha rifiutato il filtro per paese" >&2
    return 1
  fi
  rm -f "$file"
  echo "Filtro per paese attivo sulla porta $PORTA: $(paesi | tr 'a-z' 'A-Z') + rete locale."
}

rimuovi() {
  nft delete table $TABLE 2>/dev/null || true
}

case "${1:-}" in
  avvio)
    if ! paesi >/dev/null; then rimuovi; echo "Filtro per paese non configurato."; exit 0; fi
    # prima l'elenco salvato (subito, anche senza rete), poi l'aggiornamento
    applica || true
    aggiorna_elenchi
    applica
    ;;
  aggiorna)
    if ! paesi >/dev/null; then rimuovi; echo "Filtro per paese non configurato."; exit 0; fi
    aggiorna_elenchi
    applica
    ;;
  applica)
    if ! paesi >/dev/null; then rimuovi; echo "Filtro per paese non configurato."; exit 0; fi
    for p in $(paesi); do
      if [ ! -s "$CACHE/$p.v4" ]; then aggiorna_elenchi; break; fi
    done
    applica
    ;;
  rimuovi)
    rimuovi
    echo "Filtro per paese rimosso."
    ;;
  stato)
    if nft list table $TABLE >/dev/null 2>&1; then
      echo "Filtro attivo. Paesi: $(paesi | tr 'a-z' 'A-Z')"
      for p in $(paesi); do
        echo "  $p: $(wc -l < "$CACHE/$p.v4" 2>/dev/null || echo 0) reti IPv4, $(wc -l < "$CACHE/$p.v6" 2>/dev/null || echo 0) reti IPv6"
      done
      nft list chain $TABLE paese | grep -E 'counter' || true
    else
      echo "Filtro per paese non attivo."
    fi
    ;;
  *)
    echo "Uso: $0 avvio|aggiorna|applica|rimuovi|stato" >&2
    exit 2
    ;;
esac
