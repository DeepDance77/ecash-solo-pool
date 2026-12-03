# Coinbase und Auszahladresse (eCash)

## Auszahladresse
CashAddr `ecash:q…` (P2PKH) oder `ecash:p…` (P2SH); Test `ectest:`, Regtest `ecregtest:`. Alte Base58-Adressen (`1…`/`3…`) werden akzeptiert. `etoken:`-Adressen werden abgelehnt. CashAddr-Prüfsumme und Kodierung sind gegen die Testvektoren der CashAddr-Spezifikation geprüft. Die Node-Gegenprobe (`validateaddress` muss dasselbe Script liefern) ist **ungeprüft**.

Im Miner trägst du den Benutzernamen am besten **ohne** `ecash:` ein: `qq…xyz.worker1`.

## Coinbase-Aufbau
Transaktionsversion 2, ein Input (BIP34-Höhe, Pool-Tag `/xec-solo/`, Extranonce), Outputs: **[dein Anteil, Miner Fund, Staking Reward]**. Der Miner-Anteil ist `coinbasevalue` minus die Mindestwerte der Pflicht-Outputs.

## Pflicht-Outputs (eCash-Konsens)
- **Miner Fund**: Zahlung an eine feste P2SH-Adresse, Mindestbetrag laut Vorlage.
- **Staking Reward**: Script wechselt pro Block, nur vorhanden, wenn die Node mit Avalanche-Staking-Rewards läuft und einen Gewinner kennt.

Das Dashboard zeigt „Dein Anteil bei einem Blockfund" mit Aufschlüsselung.

## Annahmen (ungeprüft)
- Reihenfolge der Outputs in der Coinbase.
- Tx-Version 2 und Locktime werden akzeptiert.
- Reife 100 Blöcke.
- Ob Avalanche solo gefundene Blöcke finalisiert, hängt vom Netz ab und ist nicht getestet.
Ein Block gilt erst als „funktioniert", wenn `mainnet_proposal_check.py` und danach ein echter Fund bestätigt sind.
