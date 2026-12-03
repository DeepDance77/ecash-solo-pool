#!/bin/sh
# Pruefbericht fuer Raspberry Pi 5 (ARM64) und andere Docker-Hosts (Phase 16). Aendert nichts am System.
# Aufruf im Projektordner:  sh scripts/pi_check.sh [bericht.txt]
# Es werden nur lesende Befehle ausgefuehrt. Der Bericht enthaelt KEINE Passwoerter (RPC-Zugangsdaten werden nicht gelesen).
OUT="${1:-pi-bericht.txt}"
FAILS=0
: > "$OUT"

say()  { printf '%s\n' "$*" | tee -a "$OUT"; }
ok()   { say "OK      $*"; }
bad()  { say "FEHLER  $*"; FAILS=$((FAILS + 1)); }
info() { say "INFO    $*"; }
have() { command -v "$1" >/dev/null 2>&1; }
dc()   { docker compose "$@"; }

say "== eCash Solo Pool: Systembericht $(date -u '+%Y-%m-%d %H:%M:%S UTC') =="

# --- System
ARCH="$(uname -m)"
case "$ARCH" in aarch64|arm64) ok "Architektur $ARCH (ARM64)" ;; x86_64|amd64) info "Architektur $ARCH (AMD64, kein Raspberry Pi)" ;; *) bad "Architektur $ARCH wird nicht unterstuetzt" ;; esac
[ -r /proc/device-tree/model ] && info "Geraet: $(tr -d '\0' < /proc/device-tree/model)"
MEM_KB="$(sed -n 's/^MemTotal:[[:space:]]*\([0-9]*\) kB/\1/p' /proc/meminfo 2>/dev/null)"
[ -n "$MEM_KB" ] && info "RAM gesamt: $((MEM_KB / 1024)) MB" && [ "$MEM_KB" -lt 3500000 ] && bad "Weniger als 4 GB RAM: Node-Synchronisierung kann sehr langsam sein (DBCACHE_MB klein halten)"
if have vcgencmd; then
  T="$(vcgencmd measure_temp 2>/dev/null)"; info "Temperatur: $T"
  THR="$(vcgencmd get_throttled 2>/dev/null | sed 's/.*=//')"
  [ -n "$THR" ] && { [ "$THR" = "0x0" ] && ok "Keine Drosselung/Unterspannung (get_throttled=0x0)" || bad "Drosselung oder Unterspannung gemeldet (get_throttled=$THR): Netzteil/Kuehlung pruefen"; }
fi
DISK="$(df -Pk . | tail -n 1 | awk '{print int($4/1024/1024)}')"
info "Freier Speicher im Projektordner: ${DISK} GB"
[ "$DISK" -lt 20 ] && bad "Weniger als 20 GB frei: die Blockchain braucht deutlich mehr (oder PRUNE_MB setzen)"
ROOTDEV="$(df -P . | tail -n 1 | awk '{print $1}')"
case "$ROOTDEV" in /dev/mmcblk*) bad "Daten liegen auf einer SD-Karte ($ROOTDEV): fuer die Blockchain wird eine SSD dringend empfohlen" ;; *) ok "Datentraeger $ROOTDEV (keine SD-Karte)" ;; esac

# --- Docker
if ! have docker; then bad "Docker ist nicht installiert"; say "ERGEBNIS: $FAILS Fehler (Bericht: $OUT)"; exit 1; fi
info "Docker: $(docker --version 2>/dev/null)"
dc version >/dev/null 2>&1 && ok "docker compose vorhanden" || bad "docker compose (Plugin) fehlt"
STATE="$(dc ps --format '{{.Service}}={{.State}}/{{.Health}}' 2>/dev/null)"
[ -n "$STATE" ] || bad "Keine laufenden Container (docker compose up -d?)"
for svc in node pool; do
  line="$(printf '%s\n' "$STATE" | grep "^$svc=" | head -n 1)"
  case "$line" in
    "$svc=running/healthy") ok "Container $svc: running/healthy" ;;
    "$svc=running/starting"|"$svc=running/") info "Container $svc: laeuft, Healthcheck noch nicht gruen ($line)" ;;
    *) bad "Container $svc: ${line:-nicht gefunden}" ;;
  esac
done
RC="$(dc ps -q 2>/dev/null | xargs -r docker inspect -f '{{.Name}} Neustarts={{.RestartCount}}' 2>/dev/null)"
[ -n "$RC" ] && say "INFO    $RC"
STATS="$(docker stats --no-stream --format '{{.Name}}: RAM {{.MemUsage}}, CPU {{.CPUPerc}}' 2>/dev/null | grep -i ecash)"
[ -n "$STATS" ] && say "$STATS" | sed 's/^/INFO    /'

# --- Node (ueber die Docker-Schnittstelle, ohne Passwort im Bericht)
INFO="$(dc exec -T node sh -c 'u=$(sed -n "s/^RPC_USER=//p" /secrets/node-rpc.env); p=$(sed -n "s/^RPC_PASSWORD=//p" /secrets/node-rpc.env); printf "%s\n" "$p" | bitcoin-cli -rpcconnect=127.0.0.1 -rpcport=8332 -rpcuser="$u" -stdinrpcpass getblockchaininfo' 2>&1)"
if printf '%s' "$INFO" | grep -q '"blocks"'; then
  BLK="$(printf '%s' "$INFO" | sed -n 's/.*"blocks": *\([0-9]*\).*/\1/p' | head -n 1)"
  HDR="$(printf '%s' "$INFO" | sed -n 's/.*"headers": *\([0-9]*\).*/\1/p' | head -n 1)"
  CHAIN="$(printf '%s' "$INFO" | sed -n 's/.*"chain": *"\([a-z]*\)".*/\1/p' | head -n 1)"
  info "Node: Kette=$CHAIN, Bloecke=$BLK, Header=$HDR"
  [ -n "$BLK" ] && [ -n "$HDR" ] && [ "$BLK" = "$HDR" ] && ok "Node ist synchron" || info "Node synchronisiert noch (normal in den ersten Tagen)"
else
  bad "Node-RPC antwortet nicht: $(printf '%s' "$INFO" | head -n 1 | cut -c1-120)"
fi

# --- Ports
PORT_STRATUM="${STRATUM_PORT:-9877}"; PORT_DASH="${DASHBOARD_PORT:-8781}"
if have ss; then
  ss -ltn 2>/dev/null | grep -q ":$PORT_STRATUM " && ok "Stratum-Port $PORT_STRATUM lauscht" || bad "Stratum-Port $PORT_STRATUM lauscht nicht"
  ss -ltn 2>/dev/null | grep -q ":$PORT_DASH " && ok "Dashboard-Port $PORT_DASH lauscht" || bad "Dashboard-Port $PORT_DASH lauscht nicht"
  ss -ltn 2>/dev/null | grep -q ":8332 " && bad "RPC-Port 8332 ist auf dem Host erreichbar: er darf NICHT veroeffentlicht sein" || ok "RPC-Port 8332 ist auf dem Host nicht erreichbar"
else
  info "ss nicht vorhanden: Portpruefung uebersprungen"
fi
if have curl; then
  CODE="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT_DASH/api/health/live" 2>/dev/null)"
  [ "$CODE" = "200" ] && ok "Dashboard-API antwortet (HTTP 200)" || bad "Dashboard-API antwortet nicht (HTTP ${CODE:-keine Antwort})"
fi
say "Lokale IPv4-Adressen: $(hostname -I 2>/dev/null)"

say ""
if [ "$FAILS" -eq 0 ]; then say "ERGEBNIS: alles in Ordnung (Bericht: $OUT)"; else say "ERGEBNIS: $FAILS Fehler (Bericht: $OUT). Bitte den Bericht schicken."; fi
[ "$FAILS" -eq 0 ]
