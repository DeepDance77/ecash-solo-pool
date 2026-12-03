# Phase 7 – Share-Validierung und SHA256d

Stand: Code geschrieben und getestet (249 Tests insgesamt, 43 neu in dieser Phase). Header-Layout, SHA256d und Byte-Reihenfolge sind gegen **echte eCash-Daten** geprüft. Mit echten Minern und einem echten Core wurde noch nichts getestet.

## Bestandteile (`stratum/xecpool/`)
| Datei | Zweck |
|---|---|
| `header.py` | 80-Byte-Header, SHA256d, Zielvergleich, Version-Rolling |
| `shares.py` | `ShareValidator`: Job-/Zeit-/Duplikatprüfung, Hash, Netzwerk- und Share-Target, Diagnosedatensatz, Blockkandidat |

## Nachweis gegen den Core (unabhängige Referenz)
Die Tests rechnen mit den Genesis-Daten aus `kernel/chainparams.cpp`, die der Core selbst per `assert` festschreibt:
- Die **Genesis-Merkle-Wurzel** `3c2d8f85…93c2` wird aus der nachgebauten Genesis-Transaktion exakt reproduziert (prüft SHA256d, Version-1-Serialisierung mit `nTime`, `CScript`-Pushes, Byte-Reihenfolge).
- Der **Mainnet-Genesis-Hash** `0000000032fe…27e3` und der **Testnet/Regtest-Genesis-Hash** `00000001f757…9f06` werden aus den Header-Feldern exakt reproduziert.
- Veränderung eines beliebigen Feldes oder falsche Byte-Reihenfolge ändert den Hash (Gegenprobe).

## Ablauf je Share (`ShareValidator.handle_submit`)
1. **Job:** unbekannt → Fehler 21; veraltet (neuer Block) → Fehler 21, als „stale" gezählt, **kein Hash, kein Blockfund**.
2. **`ntime`:** muss zwischen `job.ntime` und `job.ntime + 600` liegen (Core erlaubt +15 min Zukunft und verlangt nicht weniger als Vorgängerzeit − 15 min). Sonst Fehler 20.
3. **Version:** `(Job-Version & ~Maske) | (version_bits & Maske)`; muss ≥ 6 bleiben.
4. **Duplikat:** gleiche (Job, Extranonce, `ntime`, Nonce, Version) in derselben Verbindung → Fehler 22. Speicher je Verbindung begrenzt (4096) und beim Disconnect freigegeben.
5. **Header:** Coinbase = `coinb1 + Extranonce1 + Extranonce2 + coinb2`, Merkle-Wurzel über den Zweig, Header packen, SHA256d.
6. **Netzwerk-Target zuerst und unabhängig:** `Hash ≤ Target aus bits der Vorlage` → **Blockkandidat**, *auch wenn* die Share-Difficulty des Miners strenger ist. Das ist der Kern von Auftragsabschnitt 13 und hat einen eigenen Test (Share-Target < Netzwerk-Target, trotzdem Blockkandidat).
7. **Share-Target:** `Diff-1-Target / Difficulty`, exakt mit `Fraction` (keine Float-Rundung). Nach einer Difficulty-Änderung gilt der alte Wert noch 30 s weiter (Karenz für Shares unterwegs).
8. Sonst Fehler 23 „Low difficulty share".

## Diagnosedatensatz je Share (Abschnitt 13)
`ShareRecord` enthält: Verbindung, IP, Worker, Job-ID, Blockhöhe, Vorlagen-ID, Share-Difficulty, Nonce, Extranonce1/2, `ntime`, Version und `version_bits`, **kompletter Header (160 Hex-Zeichen)**, Hash, Share-Target, Netzwerk-Target, beide Treffer-Flags, Status (`accepted`, `block_candidate`, `rejected`, `stale`, `duplicate`) und Ablehnungsgrund. Er geht an `on_share`; Speicherung und Anzeige folgen in Phase 13.

`ValidatorStats` zählt: geprüft, akzeptiert, abgelehnt, veraltet, doppelt, **Netzwerk-Target erreicht**, unbehandelte Blockkandidaten und Gründe.

## Blockkandidaten und Sicherheitsnetz
- Ein Kandidat geht mit allem, was zum Blockbau nötig ist (`BlockCandidate`: Job, Extranonces, `ntime`, Nonce, Version, Header, Hash), an `on_block`. **Block-Bau und `submitblock` sind Phase 8.**
- Ist **kein** Handler gesetzt, wird laut ERROR geloggt und gezählt (`block_candidates_unhandled`). Ein Block geht nie still verloren.
- Wirft der Handler, bleibt der Share akzeptiert und der Fehler wird laut geloggt.

## Gelernte Zahl (wichtig für Difficulty-Einstellungen)
Ein zufälliger Hash erreicht das Share-Target mit Wahrscheinlichkeit **≈ 2⁻³² / Difficulty**. Difficulty 1 ist also etwa ein Treffer pro 4,3 Mrd. Hashes. Tests verwenden 1e-10 als „akzeptiert jeden Hash" (Ziel auf 2²⁵⁶ gedeckelt). Mit 1e-6 hatte ich das falsch angenommen; ein eigener Test hält die Rechnung fest.

## Grenzen und Annahmen
- **Stratum-Zahlenformat:** `version`, `nbits`, `ntime` und `nonce` werden als Hex einer Zahl (big-endian) gelesen und little-endian in den Header geschrieben. Das entspricht dem gängigen Stratum-Verhalten, ist aber **nicht gegen echte Firmware geprüft**. Der End-to-End-Test nutzt einen Miner, der nach derselben Konvention rechnet. Ein echter Miner zeigt, ob die Konvention stimmt (`LIVE-CHECKS.md`).
- Die Prüfung `ntime ≥ job.ntime` ist strenger als nötig, aber sicher.
- Der Test-Miner sucht Nonces mit sehr leichten Zielen. Mit echten eCash-Zielen wurde nie ein Block gefunden.
- Hashrate (Phase 10) und VarDiff (Phase 9) fehlen noch.
