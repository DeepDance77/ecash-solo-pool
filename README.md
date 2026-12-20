# eCash Solo Pool

Eigene eCash Full Node mit Stratum-V1-Solo-Mining-Pool für Raspberry Pi 5 (ARM64), 5tratumOS und Umbrel.

## Funktionsübersicht
- Bitcoin ABC 0.34.6 (eCash) als eigener Container (RPC bleibt intern), eigener Stratum-V1-Solo-Pool (SHA256d), ein Pool-Prozess mit Dashboard.
- Blockfindung zuerst: jeder Hash ≤ Netzwerk-Target wird gebaut, gegengeprüft, mit Journal eingereicht und bis zur Reife verfolgt; Datenbank und Oberfläche sind davon unabhängig.
- VarDiff je Miner, Miner-Verwaltung, Hashrate-Fenster, Blockhistorie, Diagnose-Export je Block, Backup/Restore.
- Dashboard (React): Übersicht, Miner, Blöcke, Diagnose, Verbindung, Einstellungen.
- Keine privaten Schlüssel im Pool: Auszahlung per Coinbase direkt an **deine** Adresse.

## Status: in Entwicklung (0.1.0)
Gegen eine **simulierte** Node getestet. **Nicht gelaufen:** Docker-Bau, Test gegen eine echte eCash-Node, Raspberry Pi, umbrelOS, 5tratumOS, GitHub-Workflows. Die Mining-Funktion ist **nicht als produktionsreif freigegeben**. Offene Prüfungen: [`docs/LIVE-CHECKS.md`](docs/LIVE-CHECKS.md). Die Node wird aus dem Quelltext ohne jemalloc gebaut, weil das offizielle arm64-Binary auf dem Raspberry Pi 5 (16-KB-Seiten) abstürzt ([`docs/03-node.md`](docs/03-node.md)).

**Mainnet (Meldung des Betreibers, 2026-12-20, nicht nachgeprüft):** Pool bekommt Daten von der Node (Kachel „wartet auf Daten“ ist weg), Diagnose-Tab grün. Kein Blockfund, kein Dauertest; weiterhin nicht produktionsreif freigegeben. Einzelheiten: [`docs/LIVE-CHECKS.md`](docs/LIVE-CHECKS.md).

Läuft neben dem Peercoin Solo Pool auf demselben Pi: eigene Ports (Dashboard 8781, Stratum 9877, P2P 8333).

## Systemvoraussetzungen
Raspberry Pi 5 (4 GB, besser 8 GB) mit SSD, oder ein AMD64-/ARM64-Linux-Rechner; Docker mit Compose; ausreichend Speicher für die Blockchain (ab 100 GB frei empfohlen, oder `PRUNE_MB` setzen); Internet für die Node.

## Installation
- **Raspberry Pi 5 / Debian / Ubuntu:** [`docs/16-raspberry-pi.md`](docs/16-raspberry-pi.md). Kurzfassung: `cp .env.example .env`, `docker compose up -d`, Dashboard `http://<IP>:8781` (kein Passwort, nur im Heimnetz betreiben).
- **Umbrel:** eigener App-Store, siehe [`docs/18-umbrel.md`](docs/18-umbrel.md).
- **5tratumOS:** [`docs/17-5tratumos.md`](docs/17-5tratumos.md) (Einbindung fremder Stores ungeklärt).

## Auszahladresse (Wallet)
Der Pool hält keine Schlüssel. Erzeuge eine Adresse in **deiner eigenen** eCash-Wallet (eCash Qt oder eine Hardware-Wallet), trage sie im Dashboard unter *Einstellungen → Auszahlung* ein und bestätige. Die Adresse muss zum Netz passen (Mainnet `ecash:q…` oder `ecash:p…`). Block-Belohnungen werden direkt an sie ausgezahlt, reif nach 100 Blöcken (angenommen, ungeprüft). Details: [`docs/06-coinbase.md`](docs/06-coinbase.md).

## Miner einrichten
URL `stratum+tcp://<IP-des-Pools>:9877`, Benutzer `<Adresse ohne ecash:>.<Workername>` (oder nur der Workername, wenn die Adresse eingestellt ist), Passwort `x`. Die Seite *Verbindung* im Dashboard zeigt kopierfertige Angaben.

## Difficulty
Share-Difficulty ist je Miner fest oder automatisch (VarDiff: Minimum, Maximum, Zielzeit, Intervall). Sie hat mit dem Netzwerk-Target nichts zu tun: **Jeder** Share wird zusätzlich gegen das echte Ziel geprüft. Siehe [`docs/09-vardiff.md`](docs/09-vardiff.md).

## Blockfindung und Diagnose
Ablauf und Statuswerte: [`docs/08-blockeinreichung.md`](docs/08-blockeinreichung.md). Je Block gibt es einen Diagnose-Export mit Header-Gegenprobe: [`docs/13-diagnostik.md`](docs/13-diagnostik.md). Testminer und Regtest: [`docs/14-testumgebung.md`](docs/14-testumgebung.md).

## Backup, Restore, Updates
Dashboard → *Einstellungen → Backup* erzeugt und stellt Datenbank-Sicherungen wieder her (Details [`docs/11-backend.md`](docs/11-backend.md)). Die Blockchain muss nicht gesichert werden. Updates: Version aktualisieren (`git pull` bzw. neue Images, dann `docker compose up -d`); Daten liegen in Volumes und werden nie gelöscht. Versionierung: SemVer, siehe [`docs/19-lizenzen-abhaengigkeiten.md`](docs/19-lizenzen-abhaengigkeiten.md).

## Fehlerbehebung
| Symptom | Prüfen |
|---|---|
| Keine Jobs / Miner bekommt nichts | Dashboard → Übersicht → Node: synchron? Auszahladresse gesetzt? |
| Miner „unauthorized" | Benutzername `<Adresse>.<Worker>`; Adresse zum Netz passend |
| Dashboard zeigt „Aktualisierung per Abfrage" | WebSocket blockiert (Proxy); funktioniert trotzdem |
| Verbindungsseite zeigt Container-Adresse | Dashboard über die LAN-IP aufrufen oder `POOL_HOST` setzen |
| Block „abgelehnt" | Diagnose-Export des Blocks öffnen und mitschicken |
| Pi: Container startet neu | `sh scripts/pi_check.sh` ausführen |

## Tests ausführen
Nur Python 3.11+ nötig, keine Zusatzpakete:
```
PYTHONPATH=common:backend:tests:stratum python3 -m unittest discover -s tests
```
Frontend: `cd frontend && npm install && npm test`.

## Dokumentation
- [`docs/02-architektur.md`](docs/02-architektur.md) Architektur
- [`docs/03-node.md`](docs/03-node.md) eCash-Node-Container
- [`docs/04-rpc-vorlagen.md`](docs/04-rpc-vorlagen.md) RPC und Blockvorlagen
- [`docs/05-stratum.md`](docs/05-stratum.md) Stratum-V1-Server
- [`docs/06-coinbase.md`](docs/06-coinbase.md) Coinbase und Auszahladresse
- [`docs/07-shares.md`](docs/07-shares.md) Share-Validierung und SHA256d
- [`docs/12-dashboard.md`](docs/12-dashboard.md) Web-Dashboard
- [`docs/13-diagnostik.md`](docs/13-diagnostik.md) Mining-Diagnose und Export
- [`docs/14-testumgebung.md`](docs/14-testumgebung.md) Testminer, Szenarien, Regtest
- [`docs/15-docker.md`](docs/15-docker.md) Docker, Compose, Images
- [`docs/16-raspberry-pi.md`](docs/16-raspberry-pi.md) Raspberry Pi 5
- [`docs/17-5tratumos.md`](docs/17-5tratumos.md) 5tratumOS
- [`docs/18-umbrel.md`](docs/18-umbrel.md) Umbrel
- [`docs/08-blockeinreichung.md`](docs/08-blockeinreichung.md) Blockbau, Einreichung und Status
- [`docs/09-vardiff.md`](docs/09-vardiff.md) VarDiff (Share-Difficulty je Miner)
- [`docs/10-miner-verwaltung.md`](docs/10-miner-verwaltung.md) Miner-Verwaltung und Hashrate
- [`docs/11-backend.md`](docs/11-backend.md) Backend, Datenbank, API, Zugriffsschutz
- [`docs/19-lizenzen-abhaengigkeiten.md`](docs/19-lizenzen-abhaengigkeiten.md) Lizenzen, Versionierung, Workflows
- [`docs/LIVE-CHECKS.md`](docs/LIVE-CHECKS.md) Prüfungen, die nur auf echter Hardware möglich sind

## Lizenz
[PolyForm Strict License 1.0.0](LICENSE): Nutzung für nichtkommerzielle Zwecke ist erlaubt (privat, Hobby, Bildung, gemeinnützig). Verändern, Weiterbauen, Weitergeben und kommerzielle Nutzung sind ohne Erlaubnis des Urhebers nicht erlaubt. Name und Logo „DeepDance“ gehören dem Projekt. Fremde Bestandteile (Bitcoin ABC, Peercoin Core, Bibliotheken) behalten ihre eigenen Lizenzen, siehe [`docs/19-lizenzen-abhaengigkeiten.md`](docs/19-lizenzen-abhaengigkeiten.md). Enthält keinen Code aus 5tratumOS, AxeSuite oder ckpool.
