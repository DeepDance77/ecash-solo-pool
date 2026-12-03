# RPC und Blockvorlagen (eCash)

- `getblocktemplate` wird mit `{}` (plus `longpollid`) aufgerufen, **ohne** `rules` (kein SegWit bei eCash).
- `coinbasevalue` = Subvention + Gebühren. Der Miner-Anteil ist `coinbasevalue` − Summe der Pflicht-Mindestwerte (Miner Fund, Staking Reward).
- Pflicht-Outputs werden aus der Vorlage gelesen (siehe `06-coinbase.md`). Fehlen sie, meldet der Pool die Warnung `no-required-outputs`.
- Beträge müssen ganze Satoshi sein (1 XEC = 100). Dezimalwerte werden abgelehnt, keine Einheiten werden geraten.
- Prüfung: `getblocktemplate` mit `{"mode":"proposal","data":<hex>}`; bei `submitblock` → `rejected` ohne Grund holt der Pool den Grund per Proposal.
- Block: 80-Byte-Header, Anzahl Transaktionen, Coinbase, Transaktionen. Keine Signatur, keine Witness-Daten.
- **Ungeprüft gegen eine echte Node:** Feldnamen und Form der Vorlage. Erster Test: `scripts/gbt_dump.py` (siehe `LIVE-CHECKS.md`).
