# Phase 9 – VarDiff-System (Share-Difficulty je Miner)

Stand: Code geschrieben und getestet (345 Tests insgesamt, 58 neu in dieser Phase). Das Verhalten des Reglers ist **simuliert** (virtuelle Uhr, deterministische und Poisson-Share-Ankünfte), **nicht mit echten Minern** erprobt.

## Drei getrennte Werte (Auftragsabschnitt 8)
| | Wert | Wer ändert ihn |
|---|---|---|
| A | eCash-Netzwerk-Difficulty / -Target | niemand, kommt aus `bits` der Vorlage |
| B | Pool-Einstellungen für die Share-Difficulty (Start, Minimum, Maximum, Modus …) | Betreiber |
| C | Share-Difficulty **je Miner** | der Regler, pro Verbindung individuell |

Die Share-Difficulty beeinflusst nie, ob ein Block gefunden wird. Das war schon in Phase 7 abgesichert (Netzwerk-Target wird unabhängig geprüft) und hat dort einen eigenen Test.

## Bestandteile (`stratum/xecpool/vardiff.py`)
`VarDiffConfig` (validierte Einstellungen), `VarDiffController` (reine Logik, Zeit wird übergeben), `VarDiffManager` (Anbindung an den Server). Zusätzlich im Server: `set_session_difficulty` (ändert **nur diesen Miner**, sendet danach den aktuellen Job mit `clean_jobs=false`) und `resend_job`. In `shares.py` meldet jeder Share jetzt `credited_difficulty`, also die Difficulty, deren Ziel der Hash tatsächlich erreicht hat (wichtig in der Karenzzeit nach einer Änderung).

## Einstellungen
| Auftrag | Schlüssel | Standard | Grenzen |
|---|---|---|---|
| Automatik EIN/AUS | `mode` (`auto` / `fixed`) | `auto` | |
| Start Difficulty | `start_difficulty` | 256 | 1e-10 … 2⁵³ |
| Minimum | `min_difficulty` | 1 | 1e-10 … 2⁵³ |
| Maximum | `max_difficulty` | 1.000.000 | ≥ Minimum |
| Keine Obergrenze | `max_difficulty = null` | – | technische Grenze 2⁵³ bleibt |
| Zielzeit pro Share | `target_share_time` | 15 s | 1 … 300 |
| Anpassungsintervall | `retarget_interval` | 60 s | 5 … 3600 |
| Max. Änderung je Schritt | `max_step` (Faktor) | 4 | 1,1 … 1024 |
| *zusätzlich* | `variance` (Hysterese) | 0,4 | 0 … 0,9 |
| *zusätzlich* | `min_shares` | 8 | 1 … 100 |
| *zusätzlich* | `ema_alpha` | 0,3 | 0,05 … 1 |
| *zusätzlich* | `round_power_of_two` | an | |
| *zusätzlich* | `honor_suggested` | an | |

Technische Grenzen: untere 1e-10 (praktisch sinnvoll erst ab etwa 0,001), obere 2⁵³ (größte als JSON-Zahl exakt darstellbare ganze Zahl). „Ohne Maximum" heißt: keine Betreibergrenze, die technische bleibt. Einstellungen werden strikt validiert (Typen, Bereiche, unbekannte Schlüssel). Dauerhaftes Speichern folgt in Phase 11, Anzeige in Phase 12.

## Verfahren
1. **Hashrate** je Miner aus den gutgeschriebenen Shares: `H = Σ Difficulty · 2³² / Zeit`.
2. **Zielwert:** `D = H · Zielzeit / 2³²`, im Mittel ein Share pro Zielzeit.
3. **Entscheidung** erst bei genug Daten, an festen Messzeitpunkten (1×, 2×, 4× Intervall), mit gleitendem Mittelwert, Hysterese, Zwei-Fenster-Bestätigung bei moderaten Abweichungen (< Faktor 2), Schrittbegrenzung, Rundung auf Zweierpotenz und den Grenzen Minimum/Maximum.
4. **Share-Flut (Burst):** Zeigt die Share-Zahl statistisch belegt (Poisson-Wahrscheinlichkeit < 0,1 %), dass der Miner viel schneller ist, wird sofort angepasst. So rampt ein 335-TH/s-Gerät in etwa 36 s von 256 auf 1.048.576.
5. **Zu wenige Shares:** Die Difficulty darf nur sinken, und nur bei statistischem Beleg oder am längsten Messzeitpunkt (4× Intervall). Die Schätzung wird dabei vorsichtig gerechnet (ein zusätzlicher Share).
6. **Sprung** der Hashrate: Der Mittelwert wird nur bei statistisch belegtem Sprung durch die neue Messung ersetzt.
7. **Wiedererkennung:** Ein Miner mit gleicher IP und gleichem Worker bekommt nach einem Reconnect seine zuletzt gelernte Difficulty (bis 1 h, nur mit echten Messdaten, begrenzter Speicher).
8. **`mining.suggest_difficulty`** wird im Auto-Modus als Startwert verwendet (begrenzt auf Minimum/Maximum), im festen Modus ignoriert.
9. **Karenz:** Nach einer Änderung gilt die alte Difficulty für Shares unterwegs noch 30 s weiter (Phase 7).
10. **Laufzeitänderung:** Neue Einstellungen greifen sofort. Neue Grenzen kappen laufende Miner, der Wechsel auf „fest" setzt alle auf den Startwert.

## Was beim Tuning gefunden und behoben wurde
Die ersten Versionen schwangen im Zufallsbetrieb (Poisson), beim Hashrate-Einbruch sogar alle 60 s zwischen 1024 und 256 hin und her. Die Ursachen waren Konstruktionsfehler, keine Parameterfragen:
- Der Hashrate-Mittelwert blieb nach einer Senkung auf dem alten Wert und wurde später wieder eingemischt.
- Wiederholtes Prüfen eines wachsenden Fensters vervielfachte die Fehlalarmrate. Jetzt gibt es feste Messzeitpunkte.
- „Sprung", „Share-Flut" und „zu wenige Shares" wurden an groben Schwellen festgemacht. Jetzt entscheidet eine echte Poisson-Wahrscheinlichkeit, sonst genügte eine einzelne Glückssträhne.
- Rauschen löste moderate Schritte aus. Jetzt braucht es zwei Fenster in derselben Richtung.
- Hysterese 0,4 schwingt deutlich weniger als 0,3 (gemessen).

Die statistischen Eigenschaften sind als Regressionstests mit festen Seeds abgesichert.

## Gemessene Qualität mit den Standardwerten
Simulation, Poisson-Zufall, je 40 Seeds, „Band" = Anteil der Zeit, in der das Share-Intervall zwischen Ziel/2 und 2·Ziel liegt (gemessen ab Minute 20):

| Szenario | Median | 10 %-Quantil | schlechtester Lauf |
|---|---|---|---|
| 10 GH/s | 100 % | 95,0 % | 87,5 % |
| 1 TH/s | 100 % | 100 % | 95,0 % |
| 100 TH/s | 100 % | 97,9 % | 95,0 % |
| 335 TH/s | 100 % | 94,2 % | 85,4 % |
| alle (n = 160) | 100 % | 96,4 % | 85,4 % |

Flip-Flops (eine Anpassung macht die vorherige rückgängig): 0,37 pro Stunde und Miner.

Nach einem Sprung der Hashrate (Band ab 15 min nach dem Sprung):
| Sprung | Median | 10 %-Quantil | schlechtester Lauf |
|---|---|---|---|
| 1 → 0,1 TH/s | 100 % | 73,3 % | **24,6 %** |
| 0,1 → 1 TH/s | 100 % | 99,1 % | 79,4 % |
| 10 → 100 TH/s | 100 % | 86,7 % | 55,9 % |
| 100 → 10 TH/s | 100 % | 91,7 % | 82,1 % |
| 1 → 1,5 TH/s | 100 % | 93,7 % | **33,3 %** |

Reaktionszeit (deterministisch): Anstieg 0,1 → 1 TH/s in 52 s, Start eines 335-TH/s-Geräts in 36 s, **Einbruch 1 → 0,1 TH/s in 832 s**.

## Bekannte Grenzen (ehrlich)
- **Absenken dauert länger als Anheben.** Ist die Difficulty zu hoch, kommen nur wenige Shares, die Evidenz wächst langsam. Ein 10-facher Hashrate-Einbruch braucht deterministisch ca. 14 Minuten.
- **Einzelne Ausreißer:** In etwa 1–2 von 40 Läufen nach einem Sprung bleibt der Regler deutlich länger außerhalb des Bandes (schlechtester Lauf 24,6 % bzw. 33,3 %). Das ist keine Fehlfunktion, aber unschön. Es kann später mit echten Daten verbessert werden.
- Der Regler ist nur gegen simulierte Share-Folgen geprüft. Echte Miner können Shares gebündelt oder verzögert melden.
- Das Share-Intervall im Zielband heißt nicht, dass die Hashrate-Anzeige exakt ist. Die Hashrate-Darstellung mit mehreren Zeitfenstern folgt in Phase 10 und bleibt eine **Schätzung**.
