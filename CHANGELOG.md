# Änderungen

## 0.1.12
- Bitcoin ABC (eCash-Node) auf **0.34.7** aktualisiert (Quelltext-Prüfsumme aus der signierten Datei von download.bitcoinabc.org; Signatur nicht geprüft). Chronik-Korrekturen und ein Fix für `getavalancheinfo`. Der Pool-Code ist unverändert; die neue Node ist noch nicht auf dem Pi getestet (die CI baut sie und prüft sie gegen den Regtest).

## 0.1.11
- Die Einstellungen zeigen ganz oben die **laufende Version** (auch in `/api/settings` und `/api/health` als `version`), damit man nach einem Update sieht, ob die neue Version wirklich läuft.
- **Fehler behoben: Die Einstellungen „Datenbank-Cache“, „Maximale Verbindungen“ und „Speicher begrenzen“ wurden nur gespeichert und nie an die Node weitergegeben.** Jetzt schreibt der Pool sie in `node-tuning.env`, die die Node beim Start liest (nur Werte, die vom Standard abweichen). Sie wirken nach einem Neustart der App; liest die Node die Datei vor dem Pool, braucht es einen zweiten Neustart. Nicht mit einer echten Node getestet.
- „Speicher begrenzen“ heißt jetzt **„Prune-Modus (Speicher begrenzen)“**, mit klarerem Hilfetext.

## 0.1.10
- Das Logo oben rechts im Dashboard ist jetzt dasselbe Icon wie im App Store und als Tab-Symbol (Münze mit Spitzhacken, eigene Farbe je Coin). Keine Funktionsänderung.

## 0.1.9
- Neues Icon je Coin (Farbverlauf, eigene Farbe); Tab-Symbol des Dashboards ist jetzt dasselbe wie das Icon im App Store. Keine Funktionsänderung.

## 0.1.7
- Dashboard **zweisprachig (Deutsch/Englisch)**: Umschalter „DE | EN“ oben, die Wahl wird im Browser gemerkt; ohne Wahl richtet sich die Sprache nach dem Browser (deutsch → Deutsch, sonst Englisch). Zahlen- und Datumsformat folgen der Sprache. Hinweis: Meldungen, die das Backend selbst liefert (z. B. Fehlertexte der Server-Prüfung), erscheinen nur dann auf Englisch, wenn sie im Wörterbuch `frontend/src/lib/en.ts` stehen; sonst bleiben sie deutsch. Ein Test stellt sicher, dass jeder Dashboard-Text eine englische Übersetzung hat.
- Die Spendenadressen stehen in farbig umrandeten Feldern (je Coin eine eigene Farbe).

## 0.1.6
- Neuer Reiter **Projekt** (warum es das Projekt gibt, keine Pool-Gebühr, Betrieb auf dem eigenen Raspberry Pi, kostenlose Updates, Kontakt) und eine Zeile mit freiwilligen Spendenadressen (BCH, DGB, BTC) am Fuß jeder Seite.
- Kachel „Beste Difficulty seit letztem Block": Beim ersten Start nach dem Update wird der Wert aus den gespeicherten Shares seit dem letzten gefundenen Block nachgerechnet, statt bei 0 zu beginnen. Berechnung identisch zur Spalte „Bester Share" auf der Seite Miner. Hinweis: Ein Miner wie der Bitaxe zeigt seinen Bestwert seit *seinem* Start und zählt auch Hashes, die nie als Share gesendet wurden; der Pool kennt nur gesendete, gültige Shares.

## 0.1.5
- Dashboard (Übersicht/Node): Die Kachel „Blockhöhe“ ist ersetzt durch **„Beste Difficulty seit letztem Block“**: die höchste Difficulty, die ein Miner mit einem gültigen Share erreicht hat, mit Worker und Startzeit der Zählung. Sobald der Pool einen Block findet, beginnt die Zählung von vorn; der Bestwert der abgeschlossenen Runde steht als Hinweis daneben. Der Wert wird in der Datenbank gespeichert (neue Tabelle `pool_round`, Schema-Version 2) und übersteht Neustarts. Die Blockhöhe steht weiter beim Synchronisierungsstand und bei gefundenen Blöcken.

## 0.1.4
- Dashboard: Unter *Einstellungen → Auszahlung* und auf der Seite *Verbindung* steht jetzt, in welcher Form die Adresse einzugeben ist (im Dashboard `ecash:qr…` mit Vorsatz, im Miner ohne Vorsatz als `<Adresse>.<Workername>`). Die Texte stehen je Coin in `frontend/src/lib/coin.ts`.

## 0.1.3
- Node: Anschubhilfe für die Peer-Suche. Auf dem echten Pi blieb die Node nach dem Start bei 0 Verbindungen; ein von Hand erzwungenes `addnode … onetry` half. Ein Hintergrundprozess im Node-Container macht das jetzt selbst, solange keine Verbindung besteht (`PEER_KICK=0` schaltet es ab). Nur gegen ein gefälschtes `bitcoin-cli` getestet.
- Node-Zwischenspeicher in der Umbrel-App standardmäßig 1500 MB (vorher 300).
- Gemeinsamer Store für Peercoin und eCash: die eCash-App heißt jetzt `ppc-solo-ecash` (die App-ID muss mit der Store-ID `ppc-solo` beginnen). Anzeigename bleibt „eCash Solo Pool“.

## 0.1.2
- Fehler behoben: `fastapi` 0.165 stürzt zusammen mit `opentelemetry-api` 1.46 bei jeder Anfrage ab (Dashboard wäre nicht erreichbar gewesen). Abhängigkeit auf `<1.46` begrenzt, mit echtem FastAPI geprüft (`scripts/smoke_api.py`).
- Fehler behoben: `submitter.wait_idle()` konnte endlos laufen (hing den Release-Lauf 6 Stunden). Tests im Workflow haben jetzt ein Zeitlimit.

## 0.1.1
- Node wird aus dem Quelltext ohne jemalloc gebaut: das offizielle arm64-Binary stürzte auf dem Raspberry Pi 5 mit „Unsupported system page size“ ab. Ungetestet.
- Release-Workflow baut die Node nativ je Architektur und erzeugt ein Mehrarchitektur-Manifest.

## 0.1.0
Erste Version von eCash Solo Pool, abgeleitet aus dem Peercoin Solo Pool (Bitcoin ABC 0.34.6, CashAddr, Miner-Fund/Staking-Pflichtoutputs, ohne SegWit/PoS). Per Simulation getestet; **nicht** gegen eine echte eCash-Node.
