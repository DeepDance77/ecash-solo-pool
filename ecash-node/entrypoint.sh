#!/bin/sh
# Startet bitcoind. Erzeugt beim ersten Start zufaellige RPC-Zugangsdaten.
#  - Klartext-Passwort nur in $SECRETS_DIR/node-rpc.env (Modus 0600)
#  - bitcoin.conf enthaelt nur den gesalzenen Hash (rpcauth), nie das Passwort
# XEC_DRYRUN=1: schreibt Dateien, gibt die Startargumente aus und beendet sich (fuer Tests).
set -eu
umask 077

die() { echo "entrypoint: $*" >&2; exit 1; }

NETWORK="${ECASH_NETWORK:-main}"
DATA_DIR="${DATA_DIR:-/data}"
SECRETS_DIR="${SECRETS_DIR:-/secrets}"
ECASH_BIN="${ECASH_BIN:-bitcoind}"
RPC_PORT=8332
RPC_USER=xecpool
# Komma-getrennte Netze, die den RPC erreichen duerfen (private Docker-Netze). Der RPC-Port wird nie veroeffentlicht.
RPC_ALLOW_IP="${RPC_ALLOW_IP:-172.16.0.0/12,192.168.0.0/16,10.0.0.0/8}"
DBCACHE_MB="${DBCACHE_MB:-300}"
MAX_CONNECTIONS="${MAX_CONNECTIONS:-40}"
PRUNE_MB="${PRUNE_MB:-0}"
AVALANCHE_STAKING_REWARDS="${AVALANCHE_STAKING_REWARDS:-1}"

case "$NETWORK" in
  main) NETFLAG="" ;;
  test) NETFLAG="-testnet" ;;
  regtest) NETFLAG="-regtest" ;;
  *) die "ECASH_NETWORK must be main, test or regtest (got: $NETWORK)" ;;
esac
for v in DBCACHE_MB MAX_CONNECTIONS PRUNE_MB AVALANCHE_STAKING_REWARDS; do
  eval "val=\$$v"
  case "$val" in ''|*[!0-9]*) die "$v must be a non-negative integer" ;; esac
done
case "$RPC_ALLOW_IP" in ''|*[!0-9a-fA-F.:/,]*) die "RPC_ALLOW_IP contains invalid characters" ;; esac

mkdir -p "$DATA_DIR" "$SECRETS_DIR"
CREDS="$SECRETS_DIR/node-rpc.env"
CONF="$DATA_DIR/bitcoin.conf"

RPC_PASSWORD=""
if [ -f "$CREDS" ]; then
  RPC_PASSWORD="$(sed -n 's/^RPC_PASSWORD=//p' "$CREDS" | head -n 1)"
fi
if [ -z "$RPC_PASSWORD" ]; then
  RPC_PASSWORD="$(openssl rand -hex 32)"
  [ -n "$RPC_PASSWORD" ] || die "could not generate RPC password"
fi
tmp="$CREDS.tmp.$$"
printf 'RPC_USER=%s\nRPC_PASSWORD=%s\nRPC_PORT=%s\n' "$RPC_USER" "$RPC_PASSWORD" "$RPC_PORT" > "$tmp"
chmod 600 "$tmp"
mv "$tmp" "$CREDS"

# rpcauth-Format laut Core (httprpc.cpp): user:salt$HMAC_SHA256(key=salt, msg=password)
SALT="$(openssl rand -hex 16)"
HASH="$(printf '%s' "$RPC_PASSWORD" | openssl dgst -sha256 -hmac "$SALT" -r | cut -d' ' -f1)"
[ -n "$HASH" ] || die "could not compute rpcauth hash"

tmpc="$CONF.tmp.$$"
{
  echo "server=1"
  echo "disablewallet=1"
  echo "listen=1"
  echo "printtoconsole=1"
  echo "rpcauth=$RPC_USER:$SALT\$$HASH"
} > "$tmpc"
chmod 600 "$tmpc"
mv "$tmpc" "$CONF"

# -rpcthreads/-rpcworkqueue: mehr Luft fuer kurze Lastspitzen (Standard 4 Threads / Warteschlange 16). Long-Poll ist im Pool
# standardmaessig aus (siehe stratum/xecpool/template_manager.py), weil er je einen RPC-Thread bis zum naechsten Block belegt.
# -avalanchestakingrewards: Ohne diese Option nennt die Blockvorlage die Staking-Belohnung nicht. Bloecke, die sie nicht bezahlen, werden
# vom Avalanche-Netz nicht finalisiert. NOCH NICHT auf einer echten eCash-Node geprueft: Falls die Node mit "unknown option" abbricht,
# AVALANCHE_STAKING_REWARDS=0 setzen und die Meldung melden (docs/LIVE-CHECKS.md).
set -- "-conf=$CONF" "-datadir=$DATA_DIR" \
  "-rpcbind=0.0.0.0" "-rpcport=$RPC_PORT" \
  "-dbcache=$DBCACHE_MB" "-maxconnections=$MAX_CONNECTIONS" \
  "-rpcthreads=8" "-rpcworkqueue=64"
[ "$AVALANCHE_STAKING_REWARDS" = "1" ] && set -- "$@" "-avalanchestakingrewards=1"
OLD_IFS="$IFS"; IFS=","
for net in $RPC_ALLOW_IP; do
  [ -n "$net" ] && set -- "$@" "-rpcallowip=$net"
done
IFS="$OLD_IFS"
[ -n "$NETFLAG" ] && set -- "$@" "$NETFLAG"
[ "$PRUNE_MB" != "0" ] && set -- "$@" "-prune=$PRUNE_MB"

if [ "${XEC_DRYRUN:-0}" = "1" ]; then
  echo "DRYRUN: $ECASH_BIN $*"
  exit 0
fi
exec "$ECASH_BIN" "$@"
