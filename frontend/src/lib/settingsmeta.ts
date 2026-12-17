// Einstellungen: deutsche Beschriftungen, Gruppen und die Logik, das Formular aus dem Backend-Schema zu bauen,
// Eingaben zu pruefen (Sofortrueckmeldung; der Server bleibt massgeblich) und nur Geaendertes zu senden.
import { decimalSep, getLang, tr } from "./i18n.ts";
import type { SchemaEntry, SettingValue, Settings } from "./types.ts";

export interface FieldMeta { label: string; help?: string; unit?: string; advanced?: boolean }
export interface Group { id: string; title: string; description?: string; keys: string[] }

export const FIELD_META: Record<string, FieldMeta> = {
  stratum_port: { label: "Stratum-Port", help: "Port, auf dem Miner sich verbinden. Änderung wirkt erst nach einem Neustart.", unit: "" },
  pool_hostname: { label: "Pool-Hostname", help: "Optional: Name oder IP, die Miner verwenden sollen. Leer = automatisch erkennen." },
  coinbase_tag: { label: "Coinbase-Kennung", help: "Kurzer Text, der in jedem gefundenen Block steht (höchstens 40 Zeichen, nur ASCII)." },
  miner_timeout: { label: "Miner-Zeitüberschreitung", unit: "s", help: "Verbindungen ohne Nachricht werden nach dieser Zeit getrennt." },
  max_miner_connections: { label: "Maximale Miner-Verbindungen", help: "Insgesamt gleichzeitig erlaubte Verbindungen." },
  max_connections_per_ip: { label: "Verbindungen je IP-Adresse", help: "Schützt vor Überlastung durch ein einzelnes Gerät." },
  diff_mode: { label: "Betriebsart", help: "Automatisch: die Difficulty wird je Miner angepasst. Fest: jeder Miner bekommt die Start-Difficulty." },
  start_difficulty: { label: "Start-Difficulty", help: "Wert für neue Verbindungen (bei „fest“ dauerhaft)." },
  min_difficulty: { label: "Minimum", help: "Darunter wird nie gesenkt." },
  max_difficulty: { label: "Maximum", help: "Darüber wird nie erhöht. Wird ignoriert, wenn „Ohne Obergrenze“ aktiv ist." },
  unlimited_max_difficulty: { label: "Ohne Obergrenze", help: "Keine Betreibergrenze. Eine technische Grenze von 2⁵³ bleibt bestehen." },
  target_share_time: { label: "Zielzeit pro Share", unit: "s", help: "Im Mittel soll alle so viele Sekunden ein Share eintreffen." },
  retarget_interval: { label: "Anpassungsintervall", unit: "s", help: "Frühester Abstand zwischen zwei Anpassungen (gemessen wird über mehrere Shares)." },
  max_step: { label: "Maximale Änderung je Schritt", unit: "×", help: "Faktor, um den die Difficulty pro Schritt höchstens steigt oder sinkt." },
  variance: { label: "Hysterese", advanced: true, help: "Abweichungen unterhalb dieses Anteils werden ignoriert (verhindert Hin und Her)." },
  min_shares: { label: "Mindestzahl Shares", advanced: true, help: "So viele Shares braucht eine normale Anpassung." },
  ema_alpha: { label: "Glättung", advanced: true, help: "Gewicht der neuesten Messung im gleitenden Mittelwert." },
  round_power_of_two: { label: "Auf Zweierpotenzen runden", advanced: true, help: "Stabilere, gröbere Stufen (empfohlen)." },
  honor_suggested: { label: "Vorschlag des Miners übernehmen", advanced: true, help: "Nutzt mining.suggest_difficulty als Startwert (nur im Automatikmodus)." },
  network: { label: "eCash-Netz", help: "Mainnet für echtes Mining. Änderung erst nach Neustart." },
  node_dbcache_mb: { label: "Node: Datenbank-Cache", unit: "MB", help: "Mehr beschleunigt die Synchronisierung, braucht aber RAM. Ohne eigene Änderung gilt der Wert der Installation (Umbrel/5tratumOS: 1500). Gilt erst nach Neustart der App." },
  node_max_connections: { label: "Node: Maximale Verbindungen", help: "Änderung erst nach Neustart der Node." },
  node_prune_mb: { label: "Node: Prune-Modus (Speicher begrenzen)", unit: "MB", help: "0 = Prune aus, alle Blöcke behalten. Sonst bleiben nur so viele MB an Blockdateien, ältere werden gelöscht. Das spart Platz, macht den Sync aber nicht schneller. Zurück auf 0 geht nur mit komplettem Neu-Download. Gilt erst nach Neustart der App." },
  log_level: { label: "Log-Stufe" },
  share_retention_days: { label: "Shares aufbewahren", unit: "Tage" },
  event_retention_days: { label: "Ereignisse aufbewahren", unit: "Tage" },
  store_accepted_shares: { label: "Akzeptierte Shares speichern", help: "Aus: nur Auffälliges (abgelehnt, veraltet, Blockkandidat) wird gespeichert. Spart Platz." },
};

export const GROUPS: Group[] = [
  { id: "pool", title: "Pool und Verbindungen", keys: ["stratum_port", "pool_hostname", "coinbase_tag", "miner_timeout", "max_miner_connections", "max_connections_per_ip"] },
  { id: "difficulty", title: "Difficulty", description: "Share-Difficulty der Miner. Sie hat keinen Einfluss darauf, ob ein Block gefunden wird.",
    keys: ["diff_mode", "start_difficulty", "min_difficulty", "max_difficulty", "unlimited_max_difficulty", "target_share_time", "retarget_interval", "max_step", "variance", "min_shares", "ema_alpha", "round_power_of_two", "honor_suggested"] },
  { id: "node", title: "eCash-Node", keys: ["network", "node_dbcache_mb", "node_max_connections", "node_prune_mb"] },
  { id: "logs", title: "Protokoll und Speicherung", keys: ["log_level", "share_retention_days", "event_retention_days", "store_accepted_shares"] },
];
export const CHOICE_LABELS: Record<string, Record<string, string>> = {
  diff_mode: { auto: "Automatisch", fixed: "Fest" }, network: { main: "Mainnet", test: "Testnet", regtest: "Regtest (nur zum Testen)" },
  log_level: { DEBUG: "Debug", INFO: "Info", WARNING: "Warnung", ERROR: "Fehler" },
};
/** Die Auszahladresse wird NIE ueber das allgemeine Formular geaendert, sondern nur im Bereich Auszahlung (mit Bestaetigung). */
export const EXCLUDED_KEYS = new Set(["payout_address"]);

export type Draft = Record<string, string | boolean>;

export function toDraft(settings: Settings, schema: Record<string, SchemaEntry>): Draft {
  const d: Draft = {};
  for (const [k, sc] of Object.entries(schema)) {
    if (EXCLUDED_KEYS.has(k)) continue;
    const v = settings[k];
    d[k] = sc.type === "boolean" ? v === true : v == null ? "" : sc.type === "number" || sc.type === "integer" ? String(v).replace(".", decimalSep()) : String(v);
  }
  return d;
}

export function parseNumber(text: string): number | null {
  const t = (getLang() === "en" ? text.trim().replace(/[\s,]/g, "") : text.trim().replace(/\s/g, "").replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", "."));
  if (t === "" || !/^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?$/i.test(t)) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

function coerce(sc: SchemaEntry, raw: string | boolean): { value: SettingValue } | { error: string } {
  switch (sc.type) {
    case "boolean": return { value: raw === true };
    case "choice": return sc.options.includes(String(raw)) ? { value: String(raw) } : { error: tr("Bitte eine Auswahl treffen.") };
    case "text": {
      const s = String(raw);
      if (s.length > sc.max_length) return { error: tr("Höchstens {n} Zeichen.", { n: sc.max_length }) };
      if (sc.pattern === "ascii" && /[^\x20-\x7E]/.test(s)) return { error: tr("Nur ASCII-Zeichen sind erlaubt.") };
      if (sc.pattern === "host" && s !== "" && !/^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$/.test(s)) return { error: tr("Kein gültiger Hostname oder keine gültige IP-Adresse.") };
      return { value: s };
    }
    case "integer": case "number": {
      const n = parseNumber(String(raw));
      if (n === null) return { error: tr("Bitte eine Zahl eingeben.") };
      if (sc.type === "integer" && !Number.isInteger(n)) return { error: tr("Bitte eine ganze Zahl eingeben.") };
      if (n < sc.min || n > sc.max) return { error: tr("Erlaubt ist {min} bis {max}.", { min: sc.min, max: sc.max }) };
      return { value: n };
    }
    case "address": return { value: String(raw).trim() === "" ? null : String(raw).trim() };
  }
}

/** Sofortpruefung fuer das Formular. Der Server prueft immer noch einmal (und kennt die Querbeziehungen). */
export function validateDraft(draft: Draft, schema: Record<string, SchemaEntry>): Record<string, string> {
  const errors: Record<string, string> = {};
  for (const [k, raw] of Object.entries(draft)) {
    const sc = schema[k];
    if (!sc) continue;
    const r = coerce(sc, raw);
    if ("error" in r) errors[k] = r.error;
  }
  const num = (k: string) => { const sc = schema[k]; const raw = draft[k]; return sc && raw !== undefined && !errors[k] ? parseNumber(String(raw)) : null; };
  const [mn, st, mx] = [num("min_difficulty"), num("start_difficulty"), num("max_difficulty")];
  const unlimited = draft["unlimited_max_difficulty"] === true;
  if (mn !== null && mx !== null && !unlimited && mx < mn && !errors["max_difficulty"]) errors["max_difficulty"] = tr("Das Maximum darf nicht unter dem Minimum liegen.");
  if (st !== null && mn !== null && st < mn && !errors["start_difficulty"]) errors["start_difficulty"] = tr("Die Start-Difficulty darf nicht unter dem Minimum liegen.");
  if (st !== null && mx !== null && !unlimited && st > mx && !errors["start_difficulty"]) errors["start_difficulty"] = tr("Die Start-Difficulty darf nicht über dem Maximum liegen.");
  return errors;
}

/** Nur geaenderte Werte, in den Typen, die der Server erwartet. */
export function buildPatch(original: Settings, draft: Draft, schema: Record<string, SchemaEntry>): Settings {
  const patch: Settings = {};
  for (const [k, raw] of Object.entries(draft)) {
    const sc = schema[k];
    if (!sc || EXCLUDED_KEYS.has(k)) continue;
    const r = coerce(sc, raw);
    if ("error" in r) continue;
    if (original[k] !== r.value) patch[k] = r.value;
  }
  return patch;
}

export function restartKeysIn(patch: Settings, schema: Record<string, SchemaEntry>): string[] {
  return Object.keys(patch).filter((k) => schema[k]?.restart);
}
