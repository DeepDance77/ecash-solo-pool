# Phase 5 – Stratum-V1-Server

Stand: Protokoll, Sessions und Job-Verteilung sind geschrieben und per Simulation getestet (151 Tests insgesamt, davon 70 neu in dieser Phase). **Mit echten Minern wurde nichts getestet.**

## Was zu dieser Phase gehört und was nicht
| Teil | Phase | Stand |
|---|---|---|
| Protokoll, Sessions, Job-Verteilung, Stale-Verwaltung | 5 | ✅S (dieses Dokument) |
| Coinbase, Auszahladresse, Job-Aufbau (`JobFactory`) | 6 | offen |
| Share-Prüfung, SHA256d, Merkle, Header (`ShareHandler`) | 7 | offen |
| Netzwerk-Target-Prüfung, `submitblock` | 8 | offen |
| VarDiff | 9 | ✅S, siehe `09-vardiff.md` |

Der Standard-`ShareHandler` des Servers (`RejectAllShares`) **lehnt jeden Share ausdrücklich ab**. Seit Phase 7 gibt es mit `ShareValidator` einen echten Handler (siehe `07-shares.md`), der beim Start explizit übergeben werden muss. Frühere Aussage: (Fehler 20, „share validation not available"). Der Server kann also noch **nichts minen** und produktiv nicht gestartet werden.

## Bestandteile (`stratum/xecpool/`)
| Datei | Zweck |
|---|---|
| `protocol.py` | Nachrichten parsen und validieren, Prevhash-Format, Benutzername, Version-Rolling (BIP310), Fehlercodes 20–25 |
| `session.py` | Eine Miner-Verbindung mit Zählern, Difficulty-Historie, sicherem Senden |
| `jobs.py` | `Job`, `JobFactory` (Schnittstelle), `JobRegistry` (Stale-Logik), `JobDispatcher` (Verteilung, Rebroadcast) |
| `stratum_server.py` | TCP-Server, Methoden, Limits, Ereignisse, `ShareHandler`-/`Authorizer`-Schnittstellen |

## Unterstützte Methoden
`mining.subscribe`, `mining.authorize` (mehrere Worker je Verbindung), `mining.configure` (Version-Rolling, andere Erweiterungen werden mit `false` beantwortet), `mining.suggest_difficulty`, `mining.extranonce.subscribe`, `mining.submit` (5 oder 6 Parameter), serverseitig `mining.set_difficulty` und `mining.notify`.

## Verhalten (getestet)
- **Extranonce1:** 4 Byte, je Verbindung eindeutig, Startwert zufällig (verhindert Wiederverwendung nach Neustart). **Extranonce2:** 2–8 Byte, Standard 4.
- **Reihenfolge:** Difficulty und erster Job gehen nach `subscribe` **und** `authorize` an den Miner, egal in welcher Reihenfolge diese kommen.
- **Version-Rolling:** Maske = `0x1fffe000` (BIP320) ∩ Wunsch des Miners. Bits außerhalb der Maske im Submit werden abgelehnt. Die Basisversion 6 bleibt dadurch unangetastet.
- **Prevhash:** Die 8 Wörter der Anzeige-Darstellung in umgekehrter Reihenfolge. Test gegen die unabhängig hergeleitete Definition (Header-Bytes = Anzeige-Bytes umgedreht).
- **Stale-Jobs:** `clean_jobs` (neuer Block) macht alle älteren Jobs ungültig, ein später eingereichter Share ist „stale". Jobs ohne `clean_jobs` (neue Transaktionen, neue `ntime`) bleiben gültig, bis sie aus der begrenzten Registry fallen.
- **`ntime`:** Zeitbasis des Nodes (`curtime` + vergangene Zeit), nie unter `mintime`. Rebroadcast mit frischer `ntime` alle 30 s (einstellbar).
- **Autorisierung:** Der Adressteil des Benutzernamens ist nur Anzeige, **die Auszahlung geht immer an die Adresse des Betreibers**. Optional `require_address_match`.
- **Verbindungslimits:** Gesamt (Standard 100), je IP (32), Inaktivitäts-Timeout (900 s), maximale Zeilenlänge (16 KiB), maximale Protokollfehler (10), langsame Gegenstellen werden getrennt.
- **Robustheit:** Ungültiges JSON, falsche Typen, falsche Hex-Längen, unbekannte Worker und ungültige Parameter erreichen den Share-Handler nie. Eine Ausnahme im Handler lehnt den Share ab, loggt den Fehler und behält die Verbindung (begrenzt über den Fehlerzähler). Fehlerhafte Event-Callbacks stören den Server nicht.
- **Ereignisse** (für Phase 11): `connected`, `subscribed`, `authorized`, `authorize_failed`, `disconnected` (mit Grund und Zählern), `connection_rejected`, `internal_error`.

## Gefundene und behobene Fehler (durch die Tests)
- `stop()` blockierte beim Herunterfahren: Ab Python 3.12 wartet `wait_closed()` auf alle offenen Verbindungen, die Sessions wurden aber erst danach geschlossen. Reihenfolge korrigiert, plus Zeitlimit.
- Eine unerwartete Ausnahme im Share-Handler riss die ganze Miner-Verbindung ohne Antwort ab. Jetzt wird der Share abgelehnt und die Verbindung bleibt.

## Grenzen und Annahmen
- **Stratum V1 ist nicht Teil von eCash-Node.** Formate und Fehlercodes folgen dem allgemein dokumentierten Protokoll und konnten hier nicht gegen eine Referenz oder echte Firmware geprüft werden. Verbindlich ist erst der Test mit echten Minern (`LIVE-CHECKS.md`).
- **Version-Rolling auf eCash:** Der Core lehnt nur Versionen unter 6 ab (`bad-version`). Gerollte Versionen bleiben ≥ 6, weil die Maske die Bits 0–12 nicht berührt. Ob ein per Rolling erzeugter Block wirklich akzeptiert wird, ist erst in Phase 8/14 prüfbar.
- Der Server verwendet noch keine `session_id`-Wiederaufnahme (ein Reconnect erhält eine neue Extranonce1 und einen frischen Job).
- Keine TLS-Unterstützung (Stratum V1 im Heimnetz, `stratum+tcp`).
