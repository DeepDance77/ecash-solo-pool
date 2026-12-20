# Live-Prüfungen (nur mit echter eCash-Node möglich)

Alles Folgende ist **nicht getestet**. Die Mining-Funktion ist **nicht als produktionsreif freigegeben**.

Reihenfolge nach dem Start der Node (synchron):
1. `scripts/gbt_dump.py`: zeigt die rohe Blockvorlage und ob der Pool sie versteht. **Ausgabe schicken**, falls etwas nicht passt.
2. `scripts/mainnet_proposal_check.py --address <deine Adresse>`: baut einen Block mit Nonce 0 und lässt die Node prüfen (nichts wird eingereicht). Erwartung „GÜLTIG"; die Gegenproben müssen abgelehnt werden.
3. `scripts/regtest_e2e.py` gegen eine Regtest-Node: echte Blöcke minen und annehmen lassen.
4. Miner anschließen; Shares prüfen.

Aufruf auf dem Pi: `docker exec -i <web-container> python - [--address <adresse>] < scripts/<skript>.py`

| Offen | Status |
|---|---|
| Vorlagenform (minerfund/stakingrewards) | ungeprüft |
| Output-Reihenfolge, Tx-Version 2 | ungeprüft |
| `-avalanchestakingrewards=1` | ungeprüft |
| `validateaddress` liefert scriptPubKey | ungeprüft |
| Docker-Build, arm64-Binary | ungebaut |
| Node-Bau aus Quelltext (ohne jemalloc), Start auf Pi 5 | ungetestet; offizielles Binary stürzte am Pi ab |
| Reife 100 | ungeprüft |
| Echter Blockfund | nicht erfolgt |

## Im Mainnet gemeldet (Betreiber, Stand 2026-12-20)
- [x] Pool bekommt Daten von der Node (Kachel „wartet auf Daten“ ist weg), Diagnose-Tab grün. Quelle: Meldung des Betreibers im Chat („alles erledigt und grün“), **ohne Logs, Messwerte oder Fotos**; von uns nicht nachgeprüft.
- **Kein Blockfund** gemeldet. Ein Dauertest (mehrere Tage, Neustarts, Node im Rückstand) ist nicht belegt. Der Pool bleibt **nicht produktionsreif freigegeben**.
