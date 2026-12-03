# Phase 13 – Mining-Diagnose

Ziel aus dem Auftrag (Abschnitte 12, 13): Jeder Blockfund und jeder Share muss nachvollziehbar sein, und ein gültiger Pool-Share darf nie mit einem gültigen Block verwechselt werden.

## Was aufgezeichnet wird (Tabelle `shares`)
Miner, Worker, Sitzung, IP, Job-ID, Blockvorlage, Höhe, Share-Difficulty und angerechnete Difficulty, Nonce, Extranonce1, Extranonce2, nTime, Version und Versionsbits, **der berechnete 80-Byte-Header**, **der SHA256d-Hash**, Share-Target, **Netzwerk-Target zum Zeitpunkt der Prüfung**, `meets_share_target`, `meets_network_target`, Ergebnis und Ablehnungsgrund.
Standardmäßig werden akzeptierte Shares nur gespeichert, wenn „Akzeptierte Shares speichern" an ist; Auffälliges (abgelehnt, veraltet, doppelt, Blockkandidat) wird **immer** gespeichert.

## Trennung der Begriffe
| Begriff | Bedeutung | Wo sichtbar |
|---|---|---|
| gültiger Pool-Share | Hash erfüllt das Share-Target | Zähler „Akzeptierte Shares" |
| Share auf Netzwerk-Target | Hash erfüllt das echte Blockziel aus `nBits` der Vorlage | Zähler „Shares auf Netzwerk-Target" |
| Blockkandidat | daraus wurde ein vollständiger Block gebaut | „Mögliche Blockfunde" |
| eingereicht / von der Node akzeptiert / abgelehnt | Antwort von `submitblock` und spätere Kettenprüfung | „Eingereichte/akzeptierte/abgelehnte Blöcke" |

## Diagnose-Export je Block
`GET /api/blocks/{hash}/diagnostics` (nur angemeldet), im Dashboard unter Blöcke → Verlauf → „Diagnosedatei herunterladen". Inhalt:
- Blockzeile mit Status, Antwort der Node (`submit_result`, `reject_reason`, `rpc_code`) und Zeitverlauf,
- der auslösende Share (Header, Hash, Nonce, Extranonce, Targets),
- **`header_check`**: SHA256d des gespeicherten Headers, umgekehrt als Hex, verglichen mit dem Block-Hash. `matches_block_hash: false` zeigt sofort, dass Header und Hash nicht zusammengehören,
- auf Wunsch (`include_block_hex=1`, im Dashboard automatisch) der vollständige Blockkörper, damit man ihn mit `submitblock` erneut einreichen oder gegen `decoderawtransaction`-Werkzeuge prüfen kann.
Die Datei enthält keine Zugangsdaten.

## Wie man damit einen Fehlschlag auswertet
1. Block mit Status „abgelehnt": `rpc_code` −100 bedeutet fehlgeschlagenes `CheckBlock()`, der Grund steht im `debug.log` der Node (die Einreicher-Logik ruft zusätzlich `getblocktemplate` im `proposal`-Modus auf, siehe `docs/08-blockeinreichung.md`).
2. `header_check.matches_block_hash` prüfen.
3. Share-Target und Netzwerk-Target der Zeile vergleichen: Wurde das Netzwerk-Target erreicht, muss der Block gebaut worden sein.
4. Wurde der Block nie eingereicht, gibt es in den Ereignissen einen Eintrag; Kandidaten ohne Einreichung zählt die Diagnose als „unbehandelt" (`block_candidates_unhandled`).

## Tests
`test_api.py`: Export mit passendem und unpassendem Header, Blockkörper nur auf Wunsch, 400/404 bei ungültigem/unbekanntem Hash. Frontend: Pfadkodierung (`api.test.ts`).

## Nicht geprüft
Der Export wurde nur mit simulierten Blöcken ausgelöst. Ob die Node-Antworten (`-100`, `inconclusive` …) mit einem echten Core genau so ankommen, klärt Phase 14 mit dem Regtest-Setup und die Live-Prüfung auf echter Hardware.
