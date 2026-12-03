#!/bin/sh
# Healthy, wenn der RPC-Server antwortet. Warmup (Fehler -28) zaehlt als gesund:
# der Container arbeitet dann, der Node laedt nur noch den Blockindex.
set -u
SECRETS_DIR="${SECRETS_DIR:-/secrets}"
CREDS="$SECRETS_DIR/node-rpc.env"
[ -r "$CREDS" ] || exit 1
user="$(sed -n 's/^RPC_USER=//p' "$CREDS" | head -n 1)"
pass="$(sed -n 's/^RPC_PASSWORD=//p' "$CREDS" | head -n 1)"
port="$(sed -n 's/^RPC_PORT=//p' "$CREDS" | head -n 1)"
case "${ECASH_NETWORK:-main}" in test) net="-testnet" ;; regtest) net="-regtest" ;; *) net="" ;; esac
out="$(printf '%s\n' "$pass" | "${ECASH_CLI:-bitcoin-cli}" -rpcconnect=127.0.0.1 -rpcport="$port" -rpcuser="$user" -stdinrpcpass $net getblockchaininfo 2>&1)"
rc=$?
[ "$rc" -eq 0 ] && exit 0
case "$out" in *"error code: -28"*) exit 0 ;; esac
exit 1
