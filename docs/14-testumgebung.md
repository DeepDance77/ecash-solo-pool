# Phase 14 – Testumgebung für die Blockfindung

Ziel (Auftrag, Abschnitt 14): reproduzierbare Tests der gesamten Blockkonstruktion, ein eigener Stratum-Testminer, Vergleich mit eCash-Node. **Der Mining-Teil darf erst „produktionsreif" heißen, wenn die Live-Prüfung unten gegen einen echten Core bestanden ist.** Dieses Dokument trennt streng, was hier gelaufen ist und was nicht.

## Regtest
Bitcoin ABC bietet `-regtest` (CashAddr-Präfix `ecregtest`, minimales Target). **Nicht ausgeführt:** ob `bitcoind -regtest` mit unserer Vorlage PoW-Blöcke annimmt. Das prüft `scripts/regtest_e2e.py`.

## Der Testminer (`stratum/xecpool/testminer.py`)
Ein echter Stratum-V1-Client (TCP), der **nichts aus dem Pool importiert**: Coinbase, Merkle-Wurzel, Header, SHA256d, Compact-Target und Share-Target sind eigener Code. Ein Treffer ist damit eine Gegenprobe der Pool-Logik, kein Selbsttest.
`python -m xecpool.testminer --host H --port P --user ADRESSE.worker --scenario NAME` (Standard `all`, `--json` für Maschinenlesbares, `--scenario mine --blocks N` zum Minen).

| Szenario | Prüft | Erwartung |
|---|---|---|
| `block` | Hash ≤ Netzwerk-Target | angenommen, Block gebaut |
| `share` | Netzwerk-Target < Hash ≤ Share-Target | angenommen, **kein** Block |
| `low-difficulty` | Hash über Share- und Netzwerk-Target | Fehler 23 |
| `bad-nonce` | Nonce kein 8-stelliger Hex-Wert (4 Varianten) | abgelehnt |
| `tampered-merkle` | Miner rechnet mit verändertem Merkle-Zweig und „findet" damit einen Block | abgelehnt, nie eingereicht |
| `tampered-coinbase` | dasselbe mit veränderter Coinbase | abgelehnt, nie eingereicht |
| `stale` | Share für einen durch neuen Block ersetzten Job | abgelehnt |
| `duplicate` | derselbe Share zweimal | zweiter: Fehler 22 |
| `unknown-job`, `bad-extranonce2`, `unauthorized` | Protokollfehler | abgelehnt (21 / 20 / 24) |

Eine wichtige Eigenschaft, die der Test festschreibt: **Ein Hash unter dem Netzwerk-Target ist immer ein Block, auch wenn er die Pool-Difficulty verfehlt** (`test_block_is_built_even_if_pool_difficulty_is_missed`). Umgekehrt löst ein Hash zwischen Netzwerk- und Share-Target keinen Block aus.

## Automatisierte Tests (`tests/test_testminer.py`, `tests/test_regtest_script.py`)
Echter Pool (TCP, SQLite) gegen simulierten Core:
- **Weiches Netzwerk-Target** (Regtest-Minimum): Block, Blockbau mit unabhängigem Decoder (80-Byte-Header identisch mit dem des Testminers, leere `vchBlockSig`, abschließendes `0x00`), jede Fehlerklasse, veralteter Job nach neuem Block, Node lehnt mit −100 ab (Status `rejected`, Code −100, nie „akzeptiert"), ungültige Vorlage (Target passt nicht zu nBits → keine Jobs).
- **Vorlage mit drei echten Transaktionen:** Merkle-Wurzel im Header == Wurzel, unabhängig aus den Transaktions-IDs berechnet; veränderter Zweig wird abgelehnt.
- **Hartes Netzwerk-Target (2^240):** Share-Target 16× weicher. Ein Share nur über dem Share-Target wird akzeptiert und erzeugt **keinen** Block; ein Share direkt über dem Netzwerk-Target ebenfalls nicht; ein Treffer ≤ Netzwerk-Target wird Block (Zähler der Diagnose stimmen).
- **Referenzdaten:** Der Rechenweg des Testminers ergibt die Genesis-Hashes des Cores (Mainnet `0000000032fe…27e3`, Testnet/Regtest `00000001f757…9f06`).
- **Regtest-Skript im Selbsttest** gegen die simulierte Node.

### Gegenprobe (Mutationstest)
Absichtlich eingebaute Fehler im Pool werden erkannt:
| Fehler im Pool | Erkannt durch |
|---|---|
| Block nur, wenn auch Share-Target erreicht | 4 Tests |
| Netzwerk-Target um Faktor 2 zu weich | 3 Tests |
| Merkle-Zweig ignoriert | 2 Tests (zuerst **nicht** erkannt, weil die einfache Vorlage keine Transaktionen hatte; deshalb die Transaktions-Szenarien) |

## Live-Prüfung gegen echten Core (nicht ausgeführt)
`scripts/regtest_e2e.py` startet den Pool gegen eine **echte** Node im Regtest und prüft gegen deren Antworten:
1. Node läuft im Regtest (sonst Abbruch), Pool bekommt eine gültige Vorlage.
2. Fehlerfälle (veränderte Coinbase/Merkle-Wurzel, falsche Nonce, unbekannter Job …), danach **Blockhöhe unverändert**.
3. Testminer findet N Blöcke; je Block: Hash laut Node == selbst berechneter Hash, Höhe, Nonce, nBits, Merkle-Wurzel, Zeit, in der Hauptkette, **Coinbase-Ausgabe 0 == Auszahlungsskript**, Spitze der Kette, Blockhistorie des Pools.

```
bitcoind -regtest -server -rpcuser=test -rpcpassword=test -rpcbind=127.0.0.1 -rpcport=18444   # Port frei wählbar
python scripts/regtest_e2e.py --rpc-url http://127.0.0.1:18444/ --rpc-user test --rpc-password test --blocks 3
```
Erwartung: letzte Zeile `ERGEBNIS: ALLES IN ORDNUNG`. Jede Zeile `FEHLER` bitte vollständig melden, ebenso das `debug.log` der Node. Das Skript arbeitet mit einer frisch erzeugten Adresse ohne Schlüssel und verweigert alles außer Regtest.

## Grenzen
- Gegen echten Core ist **nichts** gelaufen; die Node ist simuliert. Das Format der echten Antworten (`getblock` mit Verbosity 2, `getblockheader`) ist aus dem Core-Quelltext gelesen, nicht erprobt.
- Echte Miner (ASIC, Bitaxe) sprechen Stratum mit Eigenheiten (Version-Rolling, `suggest_difficulty`). Das prüft nur Phase 16 auf echter Hardware.
- Die Testminer-Szenarien `share` und `low-difficulty` brauchen ein Netzwerk-Target, das nicht „fast alles trifft"; im Regtest-Minimum sind sie daher nur eingeschränkt aussagekräftig (der Test-Pool nutzt dafür ein eigenes, härteres Target).
