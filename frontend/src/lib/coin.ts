// Muss in JEDER Coin-Variante dieses Projekts stehen: in welcher Form die Auszahladresse eingegeben wird.
// Beim Anlegen eines weiteren Coins diese Datei anpassen (Beispieladresse, Schreibweise, Hinweis fuer den Miner).
export const COIN = {
  name: "eCash (XEC)",
  /** Beispielform, bewusst keine echte Adresse. */
  addressExample: "ecash:qr…",
  /** Dashboard, Feld „Auszahladresse“. */
  payoutHelp:
    "Form: CashAddr mit Vorsatz, z. B. ecash:qr… (Standardadresse) oder ecash:pp… (Skript-Adresse). Alte Adressen, die mit 1 oder 3 beginnen, gehen auch. Adressen mit etoken: werden abgelehnt.",
  /** Miner, Feld „Benutzername“. */
  minerUserHelp:
    "Im Miner die Adresse ohne den Vorsatz „ecash:“ eingeben: <Adresse>.<Workername>. Der Pool zahlt immer an die im Dashboard hinterlegte Adresse.",
  algoNote: "SHA-256-basierte Node: Sie arbeitet mit dem SHA-256-Verfahren (doppeltes SHA-256, „SHA256d“). Dein Miner muss dieses Verfahren beherrschen.",
  feeNote: "Die einzigen Ausgaben neben deiner Auszahlung sind die vom eCash-Netzwerk fest vorgeschriebenen (Miner Fund und Staking Reward). Sie gehören zum Protokoll und gehen nicht an dieses Projekt.",
} as const;
