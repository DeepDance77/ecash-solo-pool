# Live-Prüfungen (nur mit echter eCash-Node möglich)

Alles Folgende ist **nicht getestet**, außer was unter „Gemessen im CI“ steht. Die Mining-Funktion ist **nicht als produktionsreif freigegeben**.

Reihenfolge nach dem Start der Node (synchron):
1. `scripts/gbt_dump.py`: zeigt die rohe Blockvorlage und ob der Pool sie versteht. **Ausgabe schicken**, falls etwas nicht passt.
2. `scripts/mainnet_proposal_check.py --address <deine Adresse>`: baut einen Block mit Nonce 0 und lässt die Node prüfen (nichts wird eingereicht). Erwartung „GÜLTIG"; die Gegenproben müssen abgelehnt werden.
3. `scripts/regtest_e2e.py` gegen eine Regtest-Node: echte Blöcke minen und annehmen lassen (läuft im CI, siehe unten).
4. Miner anschließen; Shares prüfen.

Aufruf auf dem Pi: `docker exec -i <web-container> python - [--address <adresse>] < scripts/<skript>.py`

| Offen | Status |
|---|---|
| Vorlagenform (minerfund/stakingrewards) | **im Mainnet gelesen und verarbeitet** (siehe Mainnet-Vorabprüfung) |
| Output-Reihenfolge, Tx-Version 2 | ungeprüft |
| `-avalanchestakingrewards=1` | Staking-Belohnung erschien in der Mainnet-Vorlage; Wirkung der Option einzeln nicht belegt |
| `validateaddress` liefert scriptPubKey | ungeprüft |
| Node-Bau aus Quelltext, arm64-Binary | im CI gebaut und gestartet (amd64 und arm64), Pi 5 selbst nicht geprüft |
| Node-Bau aus Quelltext (ohne jemalloc), Start auf Pi 5 | ungetestet; offizielles Binary stürzte am Pi ab |
| Reife 100 | ungeprüft |
| Echter Blockfund | nicht erfolgt |

## Gemessen im CI (GitHub Actions, 2026-12-23, `.github/workflows/node-regtest.yml`)
- Die Node (Bitcoin ABC 0.34.6, aus dem Quelltext, ohne jemalloc, Prüfsumme aus `versions.env`) **baut und startet auf amd64 und arm64** (native Runner, nicht der Raspberry Pi selbst). Kein jemalloc im Programm.
- Regtest mit zwei verbundenen echten Nodes: Der Pool findet **drei Blöcke, die die echte Node annimmt** (Hash, Höhe, Nonce, nBits, Merkle-Wurzel, Zeit, Hauptkette, Coinbase zahlt an die konfigurierte Adresse). Fehlerfälle (veränderte Merkle-Wurzel/Coinbase, falsche Nonce, unbekannter Job, falsche extranonce2, nicht autorisiert) werden abgelehnt, die Blockhöhe bleibt unverändert. Auf amd64 und arm64.
- Gefunden und behoben: Im Regtest nennt die Node den Miner Fund **ohne Adressen**; der Pool lehnte das als Fehler ab. Jetzt ist das **nur im Regtest** keine Pflichtausgabe. Im Mainnet bleibt es ein Fehler.
- **Grenze (wichtig):** Im Regtest verlangt die Node **keine** Pflichtausgaben (weder Miner Fund noch Staking-Belohnung). Genau die Teile, die im Mainnet entscheidend sind (Miner-Fund-Ausgabe, Staking-Belohnung, Reihenfolge der Ausgaben, Tx-Version 2), wurden deshalb **nicht** gegen eine echte Node geprüft. Dafür bleibt `scripts/mainnet_proposal_check.py` auf einer synchronen Mainnet-Node nötig.

## Mainnet-Vorabprüfung auf dem Pi (Betreiber, 2026-12-23, `scripts/mainnet_proposal_check.py`)
Ausgabe vom Betreiber im Chat eingefügt, von mir gelesen (nicht selbst ausgeführt). Echte Mainnet-Node, synchron (Höhe 981151), Blockvorlage für Höhe 981152:
- Die Vorlage nannte **zwei Pflichtausgaben**: Miner Fund (mindestens 100.001.476 Satoshi) und Staking-Belohnung (mindestens 31.250.461 Satoshi). Der Pool hat beide gelesen; für die Auszahladresse blieben 181.252.677 Satoshi. (In einem früheren Lauf wenige Sekunden zuvor stand nur der Miner Fund in der Vorlage; die Staking-Belohnung erschien erst später. Beides wird verarbeitet.)
- Ein vom Pool gebauter Block (Nonce 0, ohne Proof-of-Work) wurde von der Mainnet-Node im proposal-Modus als **GÜLTIG** bewertet. Gegenproben (falsche Merkle-Wurzel, falscher Vorgängerhash) wurden abgelehnt.
- Die Node akzeptierte im proposal-Modus auch eine Coinbase **ohne** Pflichtausgaben, setzt sie dort also nicht durch. Ob sie beim echten Einreichen eines Blocks durchgesetzt werden, ist damit **nicht bewiesen**; der Pool schließt sie immer ein.
- **Grenze:** Der proposal-Modus prüft den Proof-of-Work nicht. Ein echter Blockfund steht weiter aus (Höhe in der Praxis: viel zu schwer für einen Heim-Miner, siehe unten „Kein Blockfund“).

## Im Mainnet gemeldet (Betreiber, Stand 2026-12-20)
- [x] Pool bekommt Daten von der Node (Kachel „wartet auf Daten“ ist weg), Diagnose-Tab grün. Quelle: Meldung des Betreibers im Chat („alles erledigt und grün“), **ohne Logs, Messwerte oder Fotos**; von uns nicht nachgeprüft.
- **Kein Blockfund** gemeldet. Ein Dauertest (mehrere Tage, Neustarts, Node im Rückstand) ist nicht belegt. Der Pool bleibt **nicht produktionsreif freigegeben**.
