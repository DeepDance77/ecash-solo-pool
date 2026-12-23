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
| Vorlagenform (minerfund/stakingrewards) | ungeprüft |
| Output-Reihenfolge, Tx-Version 2 | ungeprüft |
| `-avalanchestakingrewards=1` | ungeprüft |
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

## Im Mainnet gemeldet (Betreiber, Stand 2026-12-20)
- [x] Pool bekommt Daten von der Node (Kachel „wartet auf Daten“ ist weg), Diagnose-Tab grün. Quelle: Meldung des Betreibers im Chat („alles erledigt und grün“), **ohne Logs, Messwerte oder Fotos**; von uns nicht nachgeprüft.
- **Kein Blockfund** gemeldet. Ein Dauertest (mehrere Tage, Neustarts, Node im Rückstand) ist nicht belegt. Der Pool bleibt **nicht produktionsreif freigegeben**.
