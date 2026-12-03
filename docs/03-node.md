# Node-Container (Bitcoin ABC / eCash)

Stand: Code geschrieben und per Simulation getestet. Der Container wurde **nicht gebaut**, ein echter `bitcoind` wurde **nicht gestartet**.

| Datei | Zweck |
|---|---|
| `ecash-node/Dockerfile` | Baut Bitcoin ABC aus dem offiziellen Quelltext **ohne jemalloc**, SHA256-Prüfung des Quelltexts, Healthcheck |
| `ecash-node/versions.env` | URL und SHA256 des Quelltexts (aus der signierten Prüfsummen-Datei übernommen, Signatur nicht geprüft) |
| `ecash-node/entrypoint.sh` | Erzeugt RPC-Zugangsdaten, schreibt `bitcoin.conf` (nur `rpcauth`-Hash), startet `bitcoind` |
| `ecash-node/healthcheck.sh` | Gesund, wenn RPC antwortet; Warmup gilt als gesund |

## Sicherheit
- Zufälliges RPC-Passwort, nur in `/secrets/node-rpc.env` (0600); `bitcoin.conf` enthält nur den gesalzenen Hash.
- Wallet abgeschaltet (`disablewallet=1`): keine privaten Schlüssel auf der Node.
- RPC-Port 8332 wird nie veröffentlicht. Veröffentlicht wird nur P2P 8333.

## Einstellungen
`ECASH_NETWORK` (main/test/regtest), `DBCACHE_MB`, `MAX_CONNECTIONS`, `PRUNE_MB` (0 = aus), `RPC_ALLOW_IP`, `AVALANCHE_STAKING_REWARDS` (Standard 1, startet die Node mit `-avalanchestakingrewards=1`; **ungeprüft**, ob dieser Schalter in 0.34.6 so heißt und nötig ist).

## Warum aus dem Quelltext?
Das offizielle arm64-Binary enthält `jemalloc` für 4-KB-Speicherseiten. Der Raspberry Pi 5 nutzt standardmäßig 16-KB-Seiten, die Node bricht dort mit „Unsupported system page size“ ab (am echten Pi beobachtet). Der eigene Build läuft mit `-DUSE_JEMALLOC=OFF` (Option laut Bauanleitung von Bitcoin ABC) und prüft am Ende, dass `bitcoind` kein jemalloc mehr nutzt.

**Ungetestet:** der Bau selbst (CMake-Optionen, Paketnamen, Laufzeit-Bibliotheken) und der Start auf dem Pi. Der Release-Lauf baut jede Architektur nativ (arm64 auf einem ARM-Runner); das kann über eine Stunde dauern.
