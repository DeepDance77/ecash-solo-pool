# Phase 16 – Raspberry Pi 5 (ARM64)

> **Stand:** Diese Phase lässt sich **nur auf echter Hardware** prüfen. In der Entwicklungsumgebung gibt es keinen Raspberry Pi und keinen Docker-Daemon. Geliefert sind eine Installationsanleitung und ein **Prüfskript** (`scripts/pi_check.sh`), das auf dem Pi einen Bericht erzeugt. Es wurde nichts auf einem Pi ausgeführt. Das Skript selbst wurde mit einer Docker-Attrappe auf seine Auswertungslogik geprüft (Syntax, erkannte Zustände), nicht gegen echtes Docker.

## Empfohlene Hardware
- Raspberry Pi 5 mit **8 GB** RAM (4 GB reichen mit `DBCACHE_MB=300`, die erste Synchronisierung dauert dann länger).
- **SSD per USB oder NVMe-HAT**, keine SD-Karte: Die Blockchain schreibt viel, SD-Karten sind dafür zu langsam und verschleißen. Das Prüfskript meldet eine SD-Karte als Fehler.
- Offizielles 27-W-Netzteil und Kühlung (der Bericht zeigt Drosselung und Unterspannung über `vcgencmd get_throttled`).
- Genügend Platz: die eCash-Blockchain ist deutlich kleiner als die von Bitcoin, plane aber großzügig (empfohlen ab 100 GB frei), oder setze `PRUNE_MB` (mindestens 550).

## Installation (Raspberry Pi OS Lite 64-bit oder Debian 12 ARM64)
1. Docker installieren (offizielle Anleitung für Debian: https://docs.docker.com/engine/install/debian/) und den Benutzer in die Gruppe `docker` aufnehmen.
2. Projekt holen: `git clone https://github.com/<DEIN-NAME>/ecash-solo-pool && cd ecash-solo-pool`
3. `cp .env.example .env`, dann in `.env`:
   - **Fertige Images** (nach Phase 19): `NODE_IMAGE` und `POOL_IMAGE` auf die Images aus der GitHub Container Registry setzen und `docker compose pull`.
   - **Selbst bauen:** die beiden `ECASH_SRC_*`-Werte eintragen (stehen in `ecash-node/versions.env`), danach `docker compose build` (auf dem Pi ARM64 nativ; der Bau des Pool-Images lädt Node-Pakete und dauert einige Minuten).
4. `docker compose up -d`
5. Im Browser `http://<IP-des-Pi>:8781` öffnen (**über die IP-Adresse**, damit die Verbindungsseite die richtige Adresse vorschlägt), Auszahladresse eintragen (es gibt kein Passwort).
6. Warten, bis die Node synchron ist (Dashboard → Übersicht → Node). Erst dann gibt der Pool Jobs aus.
7. Miner auf `stratum+tcp://<IP-des-Pi>:9877`, Benutzername `<Adresse>.<Workername>`, Passwort `x` stellen.

## Prüfbericht erzeugen
```
sh scripts/pi_check.sh pi-bericht.txt
```
Der Bericht prüft Architektur, RAM, Datenträger (keine SD-Karte), Temperatur/Drosselung, Docker, Container-Zustand und Neustarts, RAM-/CPU-Verbrauch, Node-Synchronisierung, offene Ports (Stratum und Dashboard offen, **RPC-Port 8332 nicht erreichbar**) und die Dashboard-API. Er enthält keine Passwörter und ändert nichts. Bei Fehlern bitte den Bericht schicken.

## Langzeittest (Auftrag: Stabilität)
Empfohlen: 7 Tage Dauerbetrieb mit mindestens einem Miner, danach `pi_check.sh` erneut ausführen und vergleichen: RAM des Pool-Containers (`docker stats`), Neustart-Zähler der Container, Größe der Log- und Datenbankdateien (`docker system df -v`), Datenbankintegrität (`/api/health` im Dashboard, angemeldet). Stromausfall-Test: Netzstecker ziehen, wieder einstecken; erwartet wird, dass alles ohne erneute Synchronisierung zurückkommt (Node kann den Blockindex prüfen, das dauert einige Minuten).

## Bekannte Risiken (ungeprüft)
- Die Dauer der ersten Synchronisierung auf dem Pi ist **nicht gemessen**.
- Verhalten von `cap_drop: ALL` und `read_only` auf dem Pi ist ungeprüft.
- Der RAM-Verbrauch des Pool-Prozesses unter Last mit vielen Minern ist nicht gemessen (die Architektur rechnet mit wenigen Shares pro Sekunde, siehe `docs/02-architektur.md`).
