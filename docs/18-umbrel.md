# Phase 18 – Umbrel-Integration

Dateien: `umbrel/umbrel-app-store.yml`, `umbrel/ppc-solo-ecash/{umbrel-app.yml, docker-compose.yml, icon.svg}`, Erzeugungsskript `scripts/render_store.py`, Tests `tests/test_umbrel_store.py`.

## Format (aus dem öffentlichen Community-Store-Template gelesen, nicht kopiert)
- `umbrel-app-store.yml`: `id` (nur a–z und `-`), `name`.
- App-Ordner = App-ID, **die App-ID beginnt mit der Store-ID**: Es gibt EINEN gemeinsamen Store für alle DeepDance-Solo-Pools: Store `ppc-solo` (Anzeigename „DeepDance Solo Pools“), Apps `ppc-solo-pool` (Peercoin) und `ppc-solo-ecash` (eCash).
- `umbrel-app.yml` mit `manifestVersion: 1` und den üblichen Feldern; `version` als **Text**.
- `docker-compose.yml`: Dienst `app_proxy` mit `APP_HOST: <app-id>_<dienst>_1` und `APP_PORT`; die Dienste laufen als `user: "1000:1000"` mit `init: true`; Daten unter `${APP_DATA_DIR}`.
- **Nicht geprüft:** die aktuelle Umbrel-Spezifikation selbst (nur das Template wurde gelesen) und das Verhalten in einer echten umbrelOS-Installation.

## Aufbau der App
| Dienst | Aufgabe |
|---|---|
| `app_proxy` | von Umbrel eingefügt, leitet auf `web:8781` |
| `init` | legt `data/node`, `data/pool`, `data/secrets` an und setzt die Rechte (Docker legt fehlende Ordner sonst als root an) |
| `node` | eCash-Node, P2P 8333 veröffentlicht, **RPC 8332 nie** |
| `web` | Pool: Stratum 9877 und Dashboard 8781 (beide veröffentlicht; auf 5tratumOS v0.8.56 gemessen: es startet keinen `app_proxy`, die App-Kachel öffnet `<IP>:8781` direkt; auf umbrelOS umgeht der Port den App-Proxy, das Dashboard hat ein eigenes Passwort) |

Alle Daten (Blockchain, Pool-Datenbank, RPC-Zugangsdaten) liegen unter `${APP_DATA_DIR}/data`. Ein Update tauscht nur die Images; Ordner werden nie gelöscht (vom Test geprüft). Die App startet nach der Installation und nach einem Neustart automatisch (`restart: on-failure`, Umbrel startet seine Apps).

## Store veröffentlichen
Ein Umbrel-Community-Store ist ein **eigenes GitHub-Repository**, dessen Wurzel `umbrel-app-store.yml` enthält.
1. Images veröffentlichen (Phase 19: GitHub Actions bauen `ghcr.io/<DEIN-NAME>/ecash-solo-pool` und `…-node`, jeweils für amd64 und arm64).
2. Store-Inhalt erzeugen:
   ```
   python scripts/render_store.py --owner <DEIN-GITHUB-NAME> --version 0.1.2 --out ../deepdance-solo-pools-store
   ```
   Das ersetzt die Platzhalter `__GITHUB_OWNER__`, `__VERSION__`, `__STORE_REPO__` (dein Name steht erst beim Veröffentlichen fest) und bricht bei jedem übrig gebliebenen Platzhalter ab.
3. Den Ordner `ppc-solo-ecash` in das bestehende Store-Repository `deepdance-solo-pools-store` legen und dort `umbrel-app-store.yml` ersetzen. Den Ordner `ppc-solo-pool` nicht anfassen.
4. In umbrelOS: App Store → „Community App Stores" → URL `https://github.com/<DEIN-NAME>/deepdance-solo-pools-store` hinzufügen → „eCash Solo Pool" installieren.

## Hinweise für Betreiber
- Dashboard über die **IP-Adresse** aufrufen: Im Container ist die LAN-IP nicht ermittelbar, die Verbindungsseite übernimmt die Adresse aus dem Browser (oder die Einstellung „Pool-Hostname").
- Das Galerie-Feld ist absichtlich leer: Es gibt noch keine Screenshots von einer echten Installation (die vorhandenen stammen aus dem Test mit simulierten Daten und würden Funktionen vortäuschen).
- Umbrels App-Proxy kann eine eigene Anmeldung davorsetzen. Das Dashboard selbst hat seit 0.2.0 kein Passwort.

## Geprüft / nicht geprüft
Geprüft (automatisch): YAML gültig, keine Platzhalter übrig, ID-Regeln, Pflichtfelder, `APP_HOST` == `<app-id>_web_1`, Port stimmt mit dem Dashboard überein, nur 9877/8333 veröffentlicht, alle Volumes unter `${APP_DATA_DIR}/data`, gemeinsames `/secrets` für Node und Pool, `docker compose config` (mit Attrappe für den von Umbrel gelieferten `app_proxy`), Icon ist gültiges SVG.
**Nicht geprüft:** Installation in umbrelOS (ARM64 und AMD64), Verhalten des App-Proxy (WebSocket), Rechte auf den Datenordnern, das Update-Verhalten, die Veröffentlichung der Images.
