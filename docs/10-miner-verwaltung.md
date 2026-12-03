# Phase 10 – Miner-Verwaltung

Stand: Code geschrieben und getestet (392 Tests insgesamt, 47 neu in dieser Phase), einschließlich Integration mit dem echten Stratum-Server über TCP. **Mit echten Minern wurde nichts getestet.** Alle Hashrate-Werte sind **Schätzwerte** und im Datensatz so gekennzeichnet (`hashrate_is_estimate: true`).

## Bestandteile (`stratum/xecpool/miners.py`)
| Teil | Zweck |
|---|---|
| `MinerRegistry` | erkennt Miner automatisch aus Server-Ereignissen, führt Zähler, liefert `snapshot()`, `get()`, `totals()`, `recent_attempts()` |
| `RateRings` | Ringpuffer für die Hashrate-Fenster, Speicher je Miner konstant (ca. 30 KB) |
| `fanout(...)` | verteilt ein Ereignis an mehrere Verbraucher (Miner-Verwaltung, VarDiff, später Datenbank); ein Fehler in einem stört die anderen nie |

Der Server sendet dafür zusätzlich den **Benutzernamen** bei fehlgeschlagenen Anmeldungen und ein Ereignis `difficulty_changed` mit Grund `initial` für den Startwert.

## Wie Miner erkannt werden
Identität eines Miners ist der **Workername** (Teil nach dem Punkt im Benutzernamen). Er entsteht automatisch beim ersten erfolgreichen `authorize`. Verbinden sich zwei Geräte mit demselben Workernamen, werden sie als **ein** Miner mit zwei Verbindungen geführt (IPs getrennt aufgelistet). Eine Verbindung kann mehrere Worker tragen. Reconnects behalten alle Zähler.

## Angezeigte Daten je Miner (Auftragsabschnitt 9)
| Auftrag | Feld |
|---|---|
| Workername, IP | `worker`, `ip` (letzte), `ips` (aktive) |
| Verbindungsstatus | `status`: `online` / `silent` / `offline` |
| Aktuelle Hashrate | `hashrate_current` (= 5-min-Fenster) |
| Durchschnittliche Hashrate | `hashrate_average` (über die gesamte Online-Zeit) |
| Share-Difficulty | `share_difficulty` |
| Akzeptierte / abgelehnte Shares | `accepted`, `rejected` (mit Aufschlüsselung `rejected_by_reason`, `stale`, `duplicates`) |
| Letzter Share | `last_share_at`, `last_share_ago` |
| Verbindungsdauer | `connected_for` (aktuelle Verbindung), `online_seconds` (gesamt) |
| Verbindungsabbrüche | `disconnects`, `abnormal_disconnects`, `last_disconnect_reason` |
| Letzter Verbindungsversuch | `last_attempt_at` (auch fehlgeschlagene Versuche derselben IP), `last_connect_at` |

Zusätzlich: Adresse, Gerätekennung (`user_agent`), beste Share-Difficulty, Blockkandidaten und von der Node angenommene Blöcke je Miner.
`silent` heißt: verbunden, aber seit mehr als 10 min (einstellbar) kein Share. Offline-Miner bleiben in der Liste und sind als `offline` markiert.

## Hashrate (Schätzwert)
- Nur **tatsächlich akzeptierte** Shares zählen, gewichtet mit der Difficulty, die der Hash erreicht hat. Abgelehnte, veraltete und doppelte Shares erhöhen die Hashrate nie.
- Formel: `H = Σ Difficulty · 2³² / Zeit`.
- Fenster **1 min, 5 min, 15 min, 1 h, 24 h** (5-s-Buckets für bis 1 h, 60-s-Buckets für 24 h).
- **Schutz vor unrealistischen Werten:**
  - Unter **3 Shares** im Fenster gibt es **keinen Wert** (`hashrate: null`), nur die Share-Zahl. Ein einzelner Share kann so nie eine Hashrate erzeugen.
  - Jede Angabe nennt `shares` und `rel_error` (≈ 1/√n, z. B. 58 % bei 3 Shares, 32 % bei 10) sowie `reliable` (ab 10 Shares).
  - Ein Fenster, das noch nicht voll beobachtet wurde, teilt nur durch die beobachtete Zeit (`partial: true`), damit neue Miner nicht zu niedrig erscheinen.
  - Ein voll beobachtetes Fenster ohne Share ergibt 0, ein noch nicht voll beobachtetes `null`.
- Pool-Summe (`totals()`): Summe der Fenster aller Miner, nicht der Mittelwert von Raten.

## Weitere Eigenschaften
- **Verbindungsversuche:** Ein Ring der letzten 200 Versuche (verbunden, angemeldet, Anmeldung fehlgeschlagen, wegen Limit abgewiesen).
- **Speichergrenzen:** höchstens 500 Miner. Ist die Tabelle voll, wird der am längsten offline Miner verdrängt, **nie ein Online-Miner**. Sind alle online, wird ein neuer Name nicht geführt (der Miner funktioniert trotzdem) und gezählt (`dropped_miners`). So kann niemand die Anwendung mit erfundenen Workernamen aufblähen.
- **Persistenz-Schnittstelle:** `export_state()` / `import_state()` für die Datenbank (Phase 11). Der Import ist tolerant gegenüber unvollständigen und fehlerhaften Zeilen. Die Hashrate-Fenster beginnen nach einem Neustart **leer** und füllen sich neu.
- Der Snapshot wird 1 s zwischengespeichert und bei jedem Ereignis verworfen.

## Gefundene und behobene Fehler (durch die Tests)
- `import_state` stürzte bei unvollständigen Datensätzen ab. Jetzt tolerant (Standardwerte, falsche Typen ignoriert, Limit beachtet).
- Das neue Ereignis `difficulty_changed` (Grund `initial`) hat drei bestehende Tests geändert, die nur Änderungs-Ereignisse erwartet hatten. Die Tests filtern jetzt gezielt.

## Grenzen
- **Nicht mit echten Minern geprüft.** Ob Firmware mit mehreren Workern pro Verbindung oder wechselnden Namen auftritt, zeigt erst die Praxis.
- Die Hashrate ist eine Schätzung aus Shares. Bei wenigen Shares (hohe Difficulty, kurze Verbindung) ist sie unsicher, das steht in `rel_error`.
- Pool-Summe und Miner-Zahlen sind im Speicher. Dauerhafte Historie und Anzeige folgen in Phase 11 und 12.
- Zählweise: `rejected` enthält auch `stale` und `duplicates` (alles, was nicht akzeptiert wurde).
