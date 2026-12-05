// Deutsche Beschriftungen und Farbtoene fuer Zustaende. Unbekannte Werte werden unveraendert angezeigt.
import { tr } from "./i18n.ts";
import type { Tone } from "./types.ts";

export interface Label { text: string; tone: Tone }
type LabelMap = Record<string, Label>;

export function labelOf(map: LabelMap, key: string | null | undefined, fallbackTone: Tone = "muted"): Label {
  if (key == null) return { text: "—", tone: "muted" };
  const l = map[key];
  return l ? { text: tr(l.text), tone: l.tone } : { text: key, tone: fallbackTone };
}

export const NODE_STATE: LabelMap = {
  offline: { text: "Nicht erreichbar", tone: "bad" },
  auth_error: { text: "Zugangsdaten abgelehnt", tone: "bad" },
  starting: { text: "Startet", tone: "warn" },
  syncing: { text: "Synchronisiert", tone: "warn" },
  no_peers: { text: "Keine Verbindungen", tone: "warn" },
  synced: { text: "Synchron", tone: "ok" },
};

export const MINER_STATUS: LabelMap = {
  online: { text: "Online", tone: "ok" },
  silent: { text: "Keine Shares", tone: "warn" },
  offline: { text: "Offline", tone: "muted" },
};

export const BLOCK_STATUS: LabelMap = {
  candidate: { text: "Möglicher Blockfund", tone: "info" },
  submitted: { text: "Zur Node übermittelt", tone: "info" },
  node_accepted: { text: "Von der Node akzeptiert", tone: "ok" },
  network_confirmed: { text: "Im Netzwerk bestätigt", tone: "ok" },
  mature: { text: "Belohnung reif", tone: "ok" },
  rejected: { text: "Abgelehnt", tone: "bad" },
  inconclusive: { text: "Unklar (Seitenzweig?)", tone: "warn" },
  submit_error: { text: "Node nicht erreichbar, Wiederholung", tone: "warn" },
  orphaned: { text: "Verwaist (nicht in der Kette)", tone: "bad" },
};

export const PAYOUT_STATUS: LabelMap = {
  none: { text: "Keine Auszahlung", tone: "muted" },
  immature: { text: "Noch nicht reif", tone: "warn" },
  mature: { text: "Auszahlbar (reif)", tone: "ok" },
};

export const SHARE_STATUS: LabelMap = {
  accepted: { text: "Akzeptiert", tone: "ok" },
  block_candidate: { text: "Blockkandidat", tone: "info" },
  rejected: { text: "Abgelehnt", tone: "bad" },
  stale: { text: "Veraltet", tone: "warn" },
  duplicate: { text: "Doppelt", tone: "warn" },
};

export const REJECT_REASON: LabelMap = {
  "low-difficulty": { text: "Zu niedrige Difficulty", tone: "bad" },
  "stale-job": { text: "Veralteter Job (neuer Block)", tone: "warn" },
  "unknown-job": { text: "Unbekannter Job", tone: "bad" },
  "duplicate-share": { text: "Doppelter Share", tone: "warn" },
  "ntime-out-of-range": { text: "Zeitstempel außerhalb des Bereichs", tone: "bad" },
  "bad-version": { text: "Ungültige Blockversion", tone: "bad" },
  "share-ok": { text: "In Ordnung", tone: "ok" },
  "network-target-reached": { text: "Netzwerk-Target erreicht", tone: "info" },
};

export const DIFFICULTY_REASON: LabelMap = {
  initial: { text: "Startwert", tone: "muted" },
  retarget: { text: "Anpassung", tone: "info" },
  burst: { text: "Share-Flut (schnell erhöht)", tone: "info" },
  idle: { text: "Zu wenige Shares (gesenkt)", tone: "warn" },
  config: { text: "Einstellung geändert", tone: "muted" },
};

export const DISCONNECT_REASON: LabelMap = {
  eof: { text: "Vom Miner beendet", tone: "muted" },
  timeout: { text: "Zeitüberschreitung", tone: "warn" },
  "connection-error": { text: "Verbindungsfehler", tone: "warn" },
  "line-too-long": { text: "Ungültige Nachricht", tone: "bad" },
  "too-many-protocol-errors": { text: "Zu viele Protokollfehler", tone: "bad" },
};

export const ATTEMPT_OUTCOME: LabelMap = {
  connected: { text: "Verbunden", tone: "muted" },
  authorized: { text: "Angemeldet", tone: "ok" },
  auth_failed: { text: "Anmeldung fehlgeschlagen", tone: "bad" },
  rejected_limit: { text: "Wegen Limit abgewiesen", tone: "warn" },
};

export const KNOWN_ERRORS: Record<string, string> = {
  host_not_allowed: "Dieser Hostname ist nicht erlaubt. Rufe das Dashboard über die IP-Adresse oder einen lokalen Namen auf (oder trage den Namen in ALLOWED_HOSTS ein).",
  cross_site: "Die Anfrage kam von einer fremden Webseite und wurde abgelehnt.",
  already_setup: "Es gibt bereits einen Administrator.",
  confirmation_required: "Diese Aktion muss ausdrücklich bestätigt werden.",
  network: "Keine Verbindung zum Pool. Läuft er noch?",
  timeout: "Der Pool antwortet nicht (Zeitüberschreitung).",
  bad_response: "Unerwartete Antwort vom Pool.",
  internal: "Interner Fehler im Pool.",
  too_large: "Die Anfrage ist zu groß.",
};

export function describeError(code: string, message: string): string {
  const known = KNOWN_ERRORS[code];
  return known ? tr(known) : message ? tr(message) : code;
}
