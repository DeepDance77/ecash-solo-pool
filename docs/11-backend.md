# Phase 11 – Backend und Datenbank

Stand: **Logik vollständig getestet** (556 Tests insgesamt, 163 neu in dieser Phase, dreimal stabil, ohne Warnungen). **Nicht ausgeführt** werden nur zwei dünne Transportdateien, weil FastAPI und uvicorn in der Entwicklungsumgebung nicht installierbar sind: `backend/app/main.py` und `backend/app/__main__.py`. Sie enthalten keine Logik, ein Rauchtest für dich liegt bei (`scripts/smoke_api.py`).

## Entscheidungen (offen benannt)
1. **Datenbank ohne SQLAlchemy/Alembic.** Der Auftrag *empfiehlt* beide. Sie sind hier nicht installierbar, ich hätte nichts ausführen können. Stattdessen: schlanke Schicht auf `sqlite3` mit eigenem, getestetem Migrationssystem. Gleiche Tabellen, weniger RAM auf dem Pi.
2. **Stratum und Backend in einem Prozess** (`pool`-Container neben `node`), korrigiert gegenüber Phase 2. Grund: Ein interner HTTP-Kanal samt Weiterleitung und Wiederholung hätte Komplexität und RAM gekostet. Die wichtige Eigenschaft bleibt erhalten: **Der Blockweg hängt nicht an Datenbank oder Oberfläche** (nur nicht blockierende Warteschlangen). Das ist mit einem Test belegt, bei dem die Datenbank während eines Blockfunds ausfällt.
3. **API-Logik framework-unabhängig** (`ApiService` + Routentabelle + Dispatcher). FastAPI ist nur Transport. So ist fast alles getestet, was sonst ungeprüft bliebe.
4. **Kein Passwort** (ab 0.2.0, Wunsch des Betreibers), stattdessen Host-/Origin-Schutz.

## Bestandteile (`backend/app/`)
| Datei | Zweck |
|---|---|
| `migrations.py`, `db.py` | Schema (13 Tabellen), Migrationen, Transaktionen, Online-Backup |
| `settings.py` | 28 Einstellungen, strikt validiert, dauerhaft; Verlauf der Auszahladresse |
| `events.py` | Speicherung von Shares, Verbindungen, Difficulty-Änderungen, Blöcken, Node-Status, Fehlern |
| `backup.py` | Datenbank-Backup/Restore und Konfigurations-Export/Import |
| `service.py`, `routes.py` | API-Logik und Routentabelle mit Dispatcher (31 Endpunkte) |
| `netinfo.py` | Erkennung der Adresse, unter der Miner den Pool erreichen |
| `ws.py` | WebSocket-Verteiler (begrenzte Warteschlangen je Client) |
| `runtime.py`, `pool_control.py` | Verdrahtung aller Bausteine zu einem laufenden Pool |
| `main.py`, `__main__.py` | FastAPI-Transport und Einstieg *(nicht ausgeführt)* |

## Datenbank
Tabellen: Einstellungen, Auszahladresse-Verlauf, Admin, Sitzungen, Miner, Verbindungen, Shares, Difficulty-Änderungen, Blöcke, Block-Ereignisse, Node-Status, Pool-Ereignisse, Fehlerprotokoll (alles aus Auftragsabschnitt 16). Die Blockchain liegt nie hier.
- **Migrationen:** je Migration eine Transaktion, bei Fehlern vollständiger Rollback. Vor dem Migrieren einer bestehenden Datenbank entsteht automatisch eine Kopie. Eine **neuere** Datenbank als das Programm kennt wird nicht angerührt (Downgrade-Schutz).
- WAL-Modus, Fremdschlüssel an, parallele Schreiber getestet (8 Threads × 200 Zeilen ohne Verlust).
- **Speicherung ohne den Mining-Pfad zu bremsen:** `EventSink` legt Einträge nur in begrenzte Warteschlangen und schreibt gebündelt (1 s). Bei Überlast werden zuerst die ältesten Shares verworfen und gezählt. **Blöcke und Fehler gehen nie verloren.** Fällt die Datenbank aus, bleibt alles im Speicher und wird nach der Rückkehr nachgeschrieben (getestet).
- Akzeptierte Shares werden ohne den 160-Zeichen-Header gespeichert (Platz), Auffälliges (abgelehnt, veraltet, Blockkandidat) mit vollständigem Header. Einstellbar: akzeptierte Shares gar nicht speichern.
- **Aufbewahrung** (einstellbar): Shares 7 Tage, übrige Ereignisse 90 Tage. Blöcke, Miner und Adressverlauf werden nie gelöscht.

## Einstellungen (Auftragsabschnitt 17)
Alle Werte aus dem Auftrag, validiert nach Typ und Bereich, Fehler feldweise. Eine Änderung wird **ganz oder gar nicht** angewendet. Unbekannte Schlüssel werden abgelehnt. Kaputte gespeicherte Werte fallen auf den Standard zurück, statt den Start zu verhindern. Es gibt keine Geheimnisse unter den Einstellungen.
- **Sofort wirksam:** VarDiff (alle Parameter, auch Wechsel auf „fest"), Verbindungslimits und Timeout, Coinbase-Tag, Auszahladresse, Log-Level.
- **Neustart nötig** (wird angezeigt): `network`, `stratum_port`, Node-Parameter.
- Hinweis: `node_prune_mb` hat nur eine Untergrenze von 0, die Mindestgröße des Cores wurde nicht geprüft.

## Auszahladresse (Auftragsabschnitt 6)
- Prüfung gegen das gewählte Netz, Bitcoin- und Fremdnetz-Adressen werden abgelehnt.
- Eine **Änderung** einer gesetzten Adresse braucht ausdrückliche Bestätigung (`confirm`), sonst Fehler 409. Jede Änderung wird mit alter und neuer Adresse, Script und Zeitpunkt protokolliert.
- Mit erreichbarer Node gleicht `validateaddress` das Script ab; nur ein exakt gleiches Script wird akzeptiert, sonst abgelehnt.
- **Nach einer Änderung oder Entfernung sind alle bisherigen Jobs sofort ungültig**, es geht ein neuer sauberer Job raus. Ein Block kann danach nie an die alte Adresse gehen (Test: Share auf den alten Job → Fehler 21, kein Block).
- **Ohne Auszahladresse gibt der Pool keine Jobs aus.** Die Oberfläche nennt den Grund.

## Zugriffsschutz (seit 0.2.0, kein Passwort)
- Es gibt **keine Anmeldung und keine Ersteinrichtung mehr**. Jeder, der den Port 8781 erreicht, darf alles ändern. Der Pool gehört deshalb nur ins Heimnetz, der Dashboard-Port nie in eine Router-Freigabe.
- **Host-Allow-List gegen DNS-Rebinding** (`routes.host_allowed`): erlaubt sind IP-Adressen, `localhost`, Namen ohne Punkt und `*.local/.lan/.home/.internal`. Weitere Namen per Umgebungsvariable `ALLOWED_HOSTS` (kommagetrennt). Andere Namen: HTTP 403 `host_not_allowed`.
- **Herkunftsprüfung für Änderungen** (POST/PUT/PATCH/DELETE): `Origin` muss zur Adresse des Dashboards passen, `Sec-Fetch-Site: cross-site` und `Origin: null` werden abgewiesen (403 `cross_site`). Dasselbe prüft der WebSocket (Close-Code 4403).
- Eine geänderte Auszahladresse verlangt weiterhin eine Bestätigung und erzeugt das Ereignis `payout_changed`.
- Reste aus 0.1.x (Datei `secrets/setup-code`) werden beim Start gelöscht; alte Passwort-Tabellen in der Datenbank bleiben unbenutzt liegen.
- Fehler nach außen sind immer `{"error","message"}`, nie ein Stacktrace. Sicherheits-Header an jeder Antwort. Body höchstens 1 MiB. Keine Swagger-Seiten.
- Alle 30 geschützten Endpunkte sind einzeln auf „ohne Token → 401" getestet.

## Verbindungsdaten für Miner (Auftragsabschnitt 7)
Laufen Anwendung und Miner in Docker, sieht die Anwendung nur die **Container-IP**. Deshalb gilt als Empfehlung (in dieser Reihenfolge): Einstellung `pool_hostname` → Umgebungsvariable `POOL_HOST`/`HOST_IP` → **Host-Header des Browsers** → erste private Schnittstellen-IP (mit Hinweis). Es werden Stratum-URL, Benutzername (`ADRESSE.worker1`), Passwort `x` und ein kopierfertiger Block geliefert, dazu die Erklärung, wann eine Portfreigabe nötig ist. Die öffentliche IP wird nur ermittelt, wenn ein Anbieter übergeben wird (Standard aus, Datenschutz). Adressen aus `100.64.0.0/10` (Carrier-Grade-NAT) werden erkannt: dort ist keine Portfreigabe möglich.

## Sicherung und Wiederherstellung
- Backup im laufenden Betrieb (SQLite-Backup-API), sofort geprüft, es bleiben die letzten 14. Automatisch einmal täglich.
- Wiederherstellung prüft die Datei **vorher** (lesbar, Integrität, bekanntes Schema, nicht neuer als das Programm), sichert den aktuellen Stand, ersetzt atomar und öffnet neu (ggf. mit Migration). **Alle Sitzungen werden danach geschlossen**, Passwort und Einstellungen sind die des Backups.
- Konfigurations-Export/-Import: nur Einstellungen als JSON, ohne Passwort, RPC-Zugang oder Schlüssel. Beim Import gelten dieselben Prüfungen, eine andere Auszahladresse braucht Bestätigung.
- Backup-Namen werden gegen ein festes Muster geprüft (kein Pfad-Trick).

## Gefundene und behobene Fehler (durch die Tests)
- `restore_backup` scheiterte auf einer frischen Installation (Zielordner fehlte noch).
- Fehler bei widersprüchlichen Schwierigkeits-Einstellungen wurden dem falschen Feld zugeordnet.
- Die Diagnose-Statistik zählte Blockkandidaten unter „abgelehnt".
- Nach einer Wiederherstellung blieben alte Sitzungen gültig.
- Die Vorlagen-Prüfung lehnt zu leichte Targets auf Mainnet korrekt ab (der Test war falsch konfiguriert, die Schutzfunktion richtig).

## Was in `runtime.py` zusammenläuft
Datenbank, Einstellungen, Ereignis-Speicherung, Miner-Verwaltung, Vorlagen-Manager, Job-Verteilung, Stratum-Server, VarDiff, Share-Prüfung, Block-Einreicher (mit Journal-Wiederherstellung), API-Dienst, WebSocket-Verteiler und fünf Hintergrundläufe (Node-Status, Blockstatus, Miner sichern, Aufräumen, tägliches Backup). Der Gesamtpool-Test (`test_runtime.py`) fährt das mit echter SQLite-Datenbank, echtem TCP-Stratum-Server und simuliertem Core über HTTP durch: Auszahlungs-Sperre, Block vom Miner bis in Datenbank und API, Adresswechsel, Datenbankausfall, Live-Einstellungen, Neustart und sauberes Herunterfahren.

## Grenzen
- **Nicht ausgeführt:** `main.py` (FastAPI), `__main__.py` (uvicorn). Prüfung: `python scripts/smoke_api.py` nach `pip install fastapi httpx uvicorn`.
- Der Core ist simuliert. Der Weg Block → Datenbank → API ist getestet, aber nie mit einem echten eCash-Node.
- Das Journal schreibt bei einem Blockfund mit `fsync` synchron (gewollt: Block erst sichern, dann senden). Auf einer SD-Karte kostet das einige Dutzend Millisekunden, und nur bei einem Fund.
- Die Datenbank ist „eventuell konsistent": Schreiben im Sekundentakt, die Oberfläche kann dem Pool bis zu einer Sekunde hinterherhängen.
- Hinter einem Proxy (Umbrel) ist die Client-IP die des Proxys, Mit `TRUST_PROXY=1` wird `X-Forwarded-For` genutzt (nur setzen, wenn der Proxy es zuverlässig selbst setzt).
- Umbrel zeigt Apps ggf. in einem Rahmen (iframe). Dafür gibt es `FRAME_ANCESTORS`; das Verhalten ist ungeprüft.
