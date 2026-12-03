# Phase 2 – Architektur

Grundlage: `06-coinbase.md` (eCash-Regeln). Die Architektur stammt aus dem Peercoin-Solo-Pool-Projekt und wurde auf eCash angepasst.

> **Korrektur (Phase 11):** `stratum` und `backend` laufen in **einem** Prozess/Container (`pool`) neben dem `node`-Container. Begründung und Folgen: `11-backend.md`. Die Grundregel weiter unten gilt unverändert.

## 1. Container

| Container | Aufgabe | Technik |
|---|---|---|
| `node` | eCash-Node, Blockchain, RPC | Bitcoin ABC (MIT), aus dem Quelltext ohne jemalloc gebaut, Prüfsumme des Quelltexts wird verifiziert |
| `stratum` | Stratum-V1-Server, Blockbau, Share- und Blockprüfung, VarDiff, Blockeinreichung | Python 3.11+, `asyncio`, `hashlib` |
| `backend` | Dashboard-API, WebSocket, Datenbank, Einstellungen, Auth, Backup | FastAPI, SQLAlchemy, SQLite, Alembic |

Das Frontend (React, TypeScript, Vite) wird gebaut und vom `backend` als statische Dateien ausgeliefert. Das spart einen vierten Container (RAM auf dem Pi).

Entscheidung **Stratum in Python**: gleiche Sprache wie das Backend, `hashlib` rechnet SHA256 in C, die Blocklogik lässt sich direkt gegen Core-Daten testen. Last: VarDiff hält jeden Miner bei etwa einem Share je 15 s, auch 100 Miner erzeugen nur wenige Shares pro Sekunde. Sollte sich das in Phase 16 als zu langsam zeigen, bleibt die Schnittstelle zu `backend` unverändert und der Server ließe sich ersetzen.

## 2. Netze und Ports

- `xec_internal` (Docker-Netz mit `internal: true`): `node` (RPC 8332), `stratum`, `backend`. Der RPC-Port wird **nie** veröffentlicht.
- `xec_external`: nur `node` (P2P 8333 ausgehend/eingehend).
- Veröffentlicht: Stratum (Standard **9877**, einstellbar) und Dashboard (Standard 8781, einstellbar).
- RPC-Zugangsdaten werden beim ersten Start zufällig erzeugt, liegen im Volume `app-data` (Rechte 0600) und werden nie geloggt.

## 3. Grundregel: Der Blockweg hängt nicht an Datenbank oder Oberfläche

Findet ein Miner einen Block, läuft: Prüfung → Blockbau → `submitblock` → erst danach Protokoll und Datenbank. Fällt `backend` aus, geht kein Block verloren. `stratum` puffert Ereignisse (begrenzter Ringpuffer) und liefert sie nach.

## 4. Schnittstellen

- `stratum → node`: JSON-RPC. `getblocktemplate` (ohne `rules`, Long-Poll optional), `submitblock`, `getblockheader`, `getbestblockhash`, `validateaddress`, `getblockchaininfo`.
- `stratum → backend`: `POST /internal/events` (gebündelt), authentifiziert mit einem gemeinsamen Geheimnis. Ereignisse: Share, Miner verbunden/getrennt, Difficulty-Änderung, möglicher Block, Blockeinreichung.
- `backend → stratum`: `GET /internal/config` beim Start, danach Reload-Signal bei Änderungen.
- `backend → node`: nur lesende RPCs für die Statusanzeige.
- `backend → Browser`: REST und WebSocket.

## 5. Code-Module

`stratum/xecpool/`
- `rpc.py` RPC-Client mit Fehler −100-Behandlung
- `template.py` Vorlage parsen und prüfen
- `coinbase.py` Coinbase (Tx v3, Höhe + OP_0, Extranonce, Witness-Commitment)
- `merkle.py`, `header.py`, `target.py` (aus `bits`, nie aus Float-Difficulty), `block.py` (Serialisierung inkl. abschließendem `0x00`)
- `shares.py` Share-Prüfung, `jobs.py` Jobverwaltung und veraltete Jobs
- `stratum_server.py` Protokoll, `vardiff.py`, `submit.py` Blockeinreichung
- `diagnostics.py`, `events.py`

`backend/app/`: `api/`, `ws.py`, `models.py`, `db.py`, `settings_service.py`, `auth.py`, `node_status.py`, `backup.py`, `migrations/`.

## 5a. Gemeinsames Paket `common/xeccommon` (Ergaenzung ab Phase 3)
RPC-Client und Einheiten (`COIN = 1_000_000`) liegen in `common/xeccommon/` und werden von `backend` und `stratum` genutzt, damit es nur eine getestete Implementierung gibt. Nur Python-Standardbibliothek (kein `httpx`), das haelt die Images klein. Docker-Builds muessen `common/` mit installieren (Phase 15).

## 6. Block- und Auszahlungsstatus

1. **Möglicher Blockfund:** Hash ≤ Netzwerk-Target aus der aktuellen Vorlage.
2. **Eingereicht:** `submitblock` wurde gesendet.
3. **Von Node akzeptiert:** Antwort `null` **und** der Hash liegt laut `getblockheader` in der besten Kette. `"duplicate"`, `"inconclusive"` oder Fehler −100 gelten nie als Erfolg.
4. **Im Netzwerk bestätigt:** Block bleibt in der besten Kette (Tiefe wird angezeigt).
5. **Abgelehnt:** Fehler, Ablehngrund aus Antwort und `debug.log`.
6. **Auszahlung reif:** erst bei Tiefe ≥ 500 (Mainnet, `nCoinbaseMaturity`). Davor zeigt das Dashboard „nicht ausgezahlt".

## 7. Entscheidungen und offene Punkte

- Node-Pruning: Standard wird in Phase 3 nach Messung der Kettengröße entschieden. Mit Pruning sind alte `getblock`-Abfragen nicht möglich, deshalb nutzt die Blockhistorie `getblockheader`.
- Dashboard ohne Login (ab 0.2.0), geschützt durch Host-/Origin-Prüfung; nur im Heimnetz betreiben.
- Port 8781 für das Dashboard ist willkürlich gewählt und einstellbar.
- Testnet-Adresspräfixe sind noch nicht geprüft.
