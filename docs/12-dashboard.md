# Phase 12 – Web-Dashboard

Quelltext: `frontend/` (React 19, TypeScript, Bau mit esbuild). Ergebnis: `frontend/dist/` (eine HTML-Datei, ein JS-, ein CSS-Bündel, kein Inline-Skript).
Das Backend liefert `dist/` aus (`static_dir` in `backend/app/main.py`).

## Aufbau
| Teil | Datei | Aufgabe |
|---|---|---|
| Logik (ohne React, vollständig getestet) | `src/lib/*` | API-Client, WebSocket mit Wiederverbindung, Formatierung (deutsch), Bezeichnungen, Darstellungsmodelle, Einstellungs-Validierung |
| Zustand | `src/store.tsx` | Live-Daten (keine Anmeldung), Abfrage als Ersatz |
| Bausteine | `src/ui.tsx` | Karten, Tabellen, Dialoge, Kopieren |
| Ansichten | `src/views/*` | Übersicht (A Node, B Pool, D Wallet, E Difficulty), Miner (C), Blöcke (F), Diagnose (G), Verbindung, Einstellungen |

## Verhalten, das dem Auftrag entspricht
- **Drei Difficulty-Werte getrennt:** Netzwerk-Difficulty (Wert der Blockspitze, mit Hinweis, dass nur das Target aus der Blockvorlage zählt), Pool-Einstellung und Miner-Difficulty stehen an verschiedenen Stellen mit Erklärung.
- **Netzwerk-Target** kommt nur aus der Blockvorlage; ohne Vorlage steht dort „—" und der Grund, nie ein errechneter Wert.
- **Hashrate** ist überall als Schätzung gekennzeichnet; zu wenig Shares ergibt „—" mit Begründung.
- **Blockstatus** unterscheidet Kandidat, zur Node übermittelt, von der Node akzeptiert, im Netz bestätigt, abgelehnt. „Auszahlbar" erst bei Reife (100 Blöcke Reife, angenommen).
- **Auszahladresse:** nur im eigenen Bereich, mit Bestätigungsdialog (alte und neue Adresse); die Prüfung auf Format und Netz macht der Server. Sie erscheint nicht im allgemeinen Formular.
- **Diagnose:** Zähler getrennt nach geprüft / akzeptiert / abgelehnt / Netzwerk-Target erreicht / Kandidat / eingereicht / von der Node akzeptiert / abgelehnt; je Share Rohdaten (Nonce, Extranonce, nTime, 80-Byte-Header, Hash, Share- und Netzwerk-Target).
- **Verbindung:** erkannte LAN-Adressen, optional öffentliche IP, Stratum-URL, Benutzername, kopierfertige Konfiguration, Erklärung zur Portfreigabe.
- **Sicherheit:** Kein Passwort, dafür Host-/Origin-Schutz im Backend und Warnhinweis in der Fußzeile, Wiederherstellung und Adressänderung nur nach Bestätigung, keine Geheimnisse im Frontend.
- **Darstellung:** hell/dunkel automatisch, ab 640 px zweispaltige Karten, Tabellen seitlich wischbar.

## Tests
| Prüfung | Befehl | Stand |
|---|---|---|
| Logik (63) | `npm test` | grün |
| Typen | `npm run typecheck` | sauber (hier nur mit Mini-Typdatei, siehe unten) |
| Browser (14, echter Chromium) | `npm run build && npm run e2e` | 14 von 14 |

Der Browser-Test startet den echten Pool (Backend, Stratum, SQLite) gegen einen **simulierten** Core, legt einen Blockfund, abgelehnte Shares und zwei Miner an (`scripts/e2e_server.py`) und prüft: Anmeldung, falsches Passwort, alle Ansichten, Einstellungen ändern und nach Neuladen wiederfinden, Adress-Dialog, Backup-Dialog, Abmelden, Smartphone-Breite, keine Konsolenfehler. Die Blockanzahl wird auf genau 1 geprüft (Regression der Doppelzählung).

## Nicht geprüft (ehrlich)
- **Vite** war nicht verfügbar; `build.mjs` nutzt esbuild (den Kern von Vite). Die Projektdateien sind für `npm install` ausgelegt, aber dieser Weg lief hier nicht.
- **Offizielle `@types/react`** fehlten; `tsc` lief gegen `sandbox/react-shim.d.ts`. Mit den echten Typen können zusätzliche Typmeldungen auftreten.
- **WebSocket im Browser:** Der Testserver kennt `/ws` nicht, getestet ist daher der Ersatzweg (Abfrage). Die Wiederverbindungslogik ist einzeln getestet (`live.test.ts`), die Verbindung zum echten WebSocket-Endpunkt nicht.
- **Auslieferung durch FastAPI** (`static_dir`) wurde nicht ausgeführt.
- Optik nur in Chromium (Desktop 1280 px, Smartphone 390 px) angesehen, nicht in Safari/Firefox.
