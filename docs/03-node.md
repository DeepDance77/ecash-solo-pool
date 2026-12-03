# Node-Container (Bitcoin ABC / eCash)

Stand: Code geschrieben und per Simulation getestet. Der Container wurde **nicht gebaut**, ein echter `bitcoind` wurde **nicht gestartet**.

| Datei | Zweck |
|---|---|
| `ecash-node/Dockerfile` | Offizielles Release-Binary (amd64/arm64), SHA256-Prüfung, Nutzer `xecpool`, Healthcheck |
| `ecash-node/versions.env` | URLs und SHA256 der Release-Dateien. **SHA256 ist absichtlich leer**, du trägst sie aus der signierten Datei der Entwickler ein |
| `ecash-node/entrypoint.sh` | Erzeugt RPC-Zugangsdaten, schreibt `bitcoin.conf` (nur `rpcauth`-Hash), startet `bitcoind` |
| `ecash-node/healthcheck.sh` | Gesund, wenn RPC antwortet; Warmup gilt als gesund |

## Sicherheit
- Zufälliges RPC-Passwort, nur in `/secrets/node-rpc.env` (0600); `bitcoin.conf` enthält nur den gesalzenen Hash.
- Wallet abgeschaltet (`disablewallet=1`): keine privaten Schlüssel auf der Node.
- RPC-Port 8332 wird nie veröffentlicht. Veröffentlicht wird nur P2P 8333.

## Einstellungen
`ECASH_NETWORK` (main/test/regtest), `DBCACHE_MB`, `MAX_CONNECTIONS`, `PRUNE_MB` (0 = aus), `RPC_ALLOW_IP`, `AVALANCHE_STAKING_REWARDS` (Standard 1, startet die Node mit `-avalanchestakingrewards=1`; **ungeprüft**, ob dieser Schalter in 0.34.6 so heißt und nötig ist).

## SHA256 eintragen
Datei `https://download.bitcoinabc.org/0.34.6/fabien-sha256sums.0.34.6.asc` öffnen. Die Zeilen für `bitcoin-abc-0.34.6-aarch64-linux-gnu.tar.gz` (Raspberry Pi) und `…x86_64-linux-gnu.tar.gz` enthalten je 64 Zeichen. Diese in `ecash-node/versions.env` hinter `ECASH_SHA256_ARM64=` bzw. `ECASH_SHA256_AMD64=` eintragen. Stimmt der Wert nicht, bricht der Build ab (gewollt). Die Signatur der Datei selbst prüfst du, wenn du den Entwicklern vertraust (GPG).
