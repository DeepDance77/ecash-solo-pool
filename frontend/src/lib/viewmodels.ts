// Darstellungslogik: macht aus API-Daten anzeigefertige Strukturen. Reine Funktionen (ohne React), daher vollstaendig testbar.
import { DASH, formatAgo, formatBytes, formatDifficulty, formatDuration, formatHashrate, formatNumber, formatPercent, formatXec, formatTime, relErrorLabel, shortHash } from "./format.ts";
import { ATTEMPT_OUTCOME, BLOCK_STATUS, DISCONNECT_REASON, MINER_STATUS, NODE_STATE, PAYOUT_STATUS, REJECT_REASON, labelOf, type Label } from "./labels.ts";
import type { Block, Miner, NodeInfo, RoundBest, PayoutInfo, PoolInfo, Tone, WindowEntry, WindowKey } from "./types.ts";
import { getLang, tr } from "./i18n.ts";

export interface Card { key: string; label: string; value: string; hint?: string; tone?: Tone; title?: string }
export interface Banner { tone: Tone; text: string }

export const WINDOW_LABELS: Array<[WindowKey, string]> = [["1m", "1 Min"], ["5m", "5 Min"], ["15m", "15 Min"], ["1h", "1 Std"], ["24h", "24 Std"]];
const STALE_TIP_SECONDS = 2 * 3600;

// ---------------------------------------------------------------- Node
export interface NodeView { status: Label; cards: Card[]; warnings: string[]; banner: Banner | null }

function bestHint(r: RoundBest | null | undefined): string {
  if (!r) return tr("wartet auf Daten des Pools");
  const parts: string[] = [];
  parts.push(r.best_difficulty > 0 ? tr("von {worker}", { worker: r.best_worker ?? tr("unbekannt") }) : tr("noch kein Share seit dem Start der Zählung"));
  parts.push(tr("Zählung seit {time}", { time: formatTime(r.since) }));
  if (r.prev_best_difficulty) parts.push(tr("Vorherige Runde: {value}", { value: formatDifficulty(r.prev_best_difficulty) }));
  return parts.join(" · ") + ". " + tr("Nach jedem gefundenen Block beginnt die Zählung neu.");
}

export function nodeView(n: NodeInfo | null): NodeView {
  if (!n) return { status: { text: tr("Unbekannt"), tone: "muted" }, cards: [], warnings: [], banner: null };
  const status = labelOf(NODE_STATE, n.state);
  const cards: Card[] = [
    { key: "status", label: tr("Node-Status"), value: status.text, tone: status.tone, hint: n.message ? tr(n.message) : undefined },
    { key: "sync", label: tr("Synchronisierung"), value: formatPercent(n.sync_percent_estimate),
      hint: tr("Schätzung der Node · {blocks} von {headers} Blöcken", { blocks: formatNumber(n.blocks), headers: formatNumber(n.headers) }) },
    { key: "bestdiff", label: tr("Beste Difficulty seit letztem Block"), value: formatDifficulty(n.round_best?.best_difficulty || null),
      hint: bestHint(n.round_best) },
    { key: "difficulty", label: tr("Netzwerk-Difficulty"), value: formatDifficulty(n.difficulty_tip),
      hint: tr("Difficulty des zuletzt gefundenen Blocks, nicht das Ziel des nächsten Blocks") },
    { key: "target", label: tr("Netzwerk-Target (nächster Block)"), value: shortHash(n.next_target, 12, 8), title: n.next_target ?? undefined,
      hint: n.next_bits ? tr("bits {bits} · aus der aktuellen Blockvorlage", { bits: n.next_bits }) : tr("wartet auf eine Blockvorlage der Node") },
    { key: "reward", label: tr("Blockbelohnung gesamt (nächster Block)"), value: formatXec(n.next_reward_units), hint: tr("Subvention plus Transaktionsgebühren") },
    { key: "share", label: tr("Dein Anteil bei einem Blockfund"), value: formatXec(n.next_miner_units),
      hint: n.next_miner_units != null ? tr("Der Rest ist im eCash-Netz Pflicht: Miner Fund {fund}, Staking {staking}", { fund: formatXec(n.next_minerfund_units), staking: n.next_staking_units ? formatXec(n.next_staking_units) : tr("keine Angabe der Node") }) : tr("wartet auf eine Blockvorlage der Node") },
    { key: "nethash", label: tr("Netzwerk-Hashrate"), value: formatHashrate(n.network_hashps), hint: tr("Schätzung der Node, Zuverlässigkeit nicht geprüft") },
    { key: "peers", label: tr("Verbundene Nodes"), value: formatNumber(n.peers), hint: n.peers_in != null ? tr("{n} eingehend · {m} ausgehend", { n: n.peers_in, m: n.peers_out ?? 0 }) : undefined },
    { key: "lastblock", label: tr("Letzter Block"), value: n.best_hash ? shortHash(n.best_hash, 10, 8) : DASH,
      hint: n.tip_age_seconds != null ? `${formatAgo(n.tip_age_seconds)} · ${formatTime(n.tip_time)}` : undefined, title: n.best_hash ?? undefined },
    { key: "ready", label: tr("Bereit für Mining"), value: n.mining_ready ? tr("Ja") : tr("Nein"), tone: n.mining_ready ? "ok" : "warn", hint: n.mining_ready_reason ? tr(n.mining_ready_reason) : undefined },
    { key: "disk", label: tr("Datengröße / Version"), value: formatBytes(n.size_on_disk), hint: n.fullversion ?? n.subversion ?? undefined },
  ];
  let banner: Banner | null = null;
  if (n.state === "offline" || n.state === "auth_error") banner = { tone: "bad", text: tr("Die eCash-Node ist nicht erreichbar{detail}. Solange das so ist, gibt es keine Blockvorlagen.", { detail: n.message ? ` (${tr(n.message)})` : "" }) };
  else if (n.state === "starting") banner = { tone: "warn", text: tr("Die Node startet noch und lädt ihren Blockindex. Das kann einige Minuten dauern.") };
  else if (n.state === "syncing") banner = { tone: "info", text: tr("Die Node synchronisiert noch ({percent}). Mining beginnt erst danach.", { percent: formatPercent(n.sync_percent_estimate, 1) }) };
  else if (n.state === "no_peers") banner = { tone: "warn", text: tr("Die Node hat keine Verbindung zu anderen Nodes. Auf Mainnet liefert sie so keine Blockvorlage.") };
  else if (n.tip_age_seconds != null && n.tip_age_seconds > STALE_TIP_SECONDS) banner = { tone: "warn", text: tr("Der letzte Block ist älter als 2 Stunden. Prüfe die Verbindung der Node.") };
  const warnings = [n.warnings, ...(n.degraded?.length ? [tr("Nicht abrufbar: {list}", { list: n.degraded.join(", ") })] : [])].filter((w): w is string => !!w);
  return { status, cards, warnings, banner };
}

// ---------------------------------------------------------------- Pool
const BLOCKED_REASONS: Record<string, string> = {
  "no payout address configured": "Es ist keine Auszahlungsadresse festgelegt. Solange das so ist, werden keine Jobs an Miner ausgegeben.",
  "waiting for a block template from the node": "Der Pool wartet auf eine Blockvorlage der Node.",
};
export function blockedReasonText(reason: string | null | undefined): string | null {
  if (!reason) return null;
  const known = BLOCKED_REASONS[reason];
  return known ? tr(known) : tr("Es werden keine Jobs ausgegeben: {reason}", { reason });
}

export interface PoolView { status: Label; cards: Card[]; banner: Banner | null; hashrates: Array<{ key: WindowKey; label: string; text: string; shares: number; note: string }> }

export function hashrateText(e: WindowEntry | undefined): { text: string; note: string } {
  if (!e) return { text: DASH, note: "" };
  if (e.hashrate == null) return { text: DASH, note: e.shares > 0 ? tr("zu wenige Shares ({n})", { n: e.shares }) : e.partial ? tr("noch nicht genug Beobachtungszeit") : tr("keine Daten") };
  const note = [e.partial ? tr("Fenster noch nicht voll") : "", e.reliable === false ? tr("unsicher {err}", { err: relErrorLabel(e.rel_error) }) : ""].filter(Boolean).join(" · ");
  return { text: formatHashrate(e.hashrate), note };
}

export function poolView(p: PoolInfo | null): PoolView {
  if (!p) return { status: { text: tr("Unbekannt"), tone: "muted" }, cards: [], banner: null, hashrates: [] };
  const s = p.status, t = p.totals;
  const blocked = blockedReasonText(s.mining_blocked_reason);
  const status: Label = !s.running ? { text: tr("Gestoppt"), tone: "bad" } : blocked ? { text: tr("Läuft, gibt keine Jobs aus"), tone: "warn" } : { text: tr("Läuft"), tone: "ok" };
  const w5 = hashrateText(t.hashrate["5m"]);
  const total = t.accepted + t.rejected;
  const cards: Card[] = [
    { key: "status", label: tr("Pool-Status"), value: status.text, tone: status.tone, hint: s.running ? tr("seit {duration}", { duration: formatDuration(s.uptime) }) : undefined },
    { key: "port", label: tr("Stratum-Port"), value: s.stratum_port != null ? String(s.stratum_port) : String(p.stratum_port) },
    { key: "miners", label: tr("Verbundene Miner"), value: tr("{n} online", { n: t.miners_online }), hint: tr("{n} offline", { n: t.miners_offline }) + (t.miners_silent ? tr(" · {n} ohne Shares", { n: t.miners_silent }) : "") },
    { key: "hashrate", label: tr("Gesamthashrate (5 Min)"), value: w5.text, hint: [tr("Schätzung aus Shares"), w5.note].filter(Boolean).join(" · ") },
    { key: "accepted", label: tr("Akzeptierte Shares"), value: formatNumber(t.accepted) },
    { key: "rejected", label: tr("Abgelehnte Shares"), value: formatNumber(t.rejected),
      hint: total ? tr("{pct} · davon {n} veraltet", { pct: formatPercent((t.rejected / total) * 100, 1), n: formatNumber(t.stale) }) : undefined, tone: total && t.rejected / total > 0.05 ? "warn" : undefined },
    { key: "blocks", label: tr("Gefundene Blöcke"), value: formatNumber(t.blocks_accepted), hint: tr("{n} Kandidaten · {m} im Verlauf", { n: formatNumber(t.block_candidates), m: formatNumber(p.blocks.total) }) },
    { key: "job", label: tr("Aktuelle Blockvorlage"), value: s.template ? tr("Höhe {n}", { n: formatNumber(s.template.height) }) : DASH,
      hint: s.template ? tr("{tx} Transaktionen · {age}", { tx: s.template.transactions, age: formatAgo(s.template.age_seconds) }) : tr("noch keine Vorlage") },
  ];
  const hashrates = (["1m", "5m", "15m", "1h", "24h"] as WindowKey[]).map((key) => {
    const e = t.hashrate[key];
    const h = hashrateText(e);
    return { key, label: tr(WINDOW_LABELS.find(([k]) => k === key)?.[1] ?? key), text: h.text, shares: e?.shares ?? 0, note: h.note };
  });
  return { status, cards, banner: blocked ? { tone: "warn", text: blocked } : null, hashrates };
}

// ---------------------------------------------------------------- Miner
export interface MinerRow {
  worker: string; status: Label; ip: string; userAgent: string; hashrate: string; hashrateNote: string; average: string; difficulty: string;
  accepted: string; rejected: string; rejectedPct: string; lastShare: string; connected: string; drops: string; dropNote: string; lastAttempt: string;
  rejectedReasons: Array<{ text: string; count: number }>; windows: Array<{ label: string; text: string; shares: number; note: string }>; bestShare: string; online: boolean;
}

export function minerRows(miners: Miner[]): MinerRow[] {
  return [...miners].sort((a, b) => Number(b.online) - Number(a.online) || a.worker.localeCompare(b.worker, getLang())).map((m) => {
    const cur = hashrateText(m.hashrate["5m"]);
    const total = m.accepted + m.rejected;
    return {
      worker: m.worker, status: labelOf(MINER_STATUS, m.status), online: m.online,
      ip: m.ips.length > 1 ? m.ips.join(", ") : (m.ip ?? DASH), userAgent: m.user_agent || DASH,
      hashrate: cur.text, hashrateNote: cur.note, average: formatHashrate(m.hashrate_average), difficulty: formatDifficulty(m.share_difficulty),
      accepted: formatNumber(m.accepted), rejected: formatNumber(m.rejected), rejectedPct: total ? formatPercent((m.rejected / total) * 100, 1) : DASH,
      lastShare: formatAgo(m.last_share_ago), connected: m.online ? formatDuration(m.connected_for) : DASH,
      drops: formatNumber(m.disconnects),
      dropNote: m.last_disconnect_reason ? tr("zuletzt: {reason}", { reason: labelOf(DISCONNECT_REASON, m.last_disconnect_reason).text }) : "",
      lastAttempt: m.last_attempt_at ? formatTime(m.last_attempt_at) : DASH,
      rejectedReasons: Object.entries(m.rejected_by_reason).sort((a, b) => b[1] - a[1]).map(([r, count]) => ({ text: labelOf(REJECT_REASON, r).text, count })),
      windows: WINDOW_LABELS.map(([k, label]) => { const h = hashrateText(m.hashrate[k]); return { label: tr(label), text: h.text, shares: m.hashrate[k]?.shares ?? 0, note: h.note }; }),
      bestShare: formatDifficulty(m.best_share_difficulty || null),
    };
  });
}

export function attemptRows(attempts: Array<{ time: number; ip: string | null; outcome: string; username?: string; reason?: string; worker?: string }>) {
  return attempts.map((a) => ({
    time: formatTime(a.time), ip: a.ip ?? DASH, outcome: labelOf(ATTEMPT_OUTCOME, a.outcome),
    detail: a.username ? tr("Benutzername „{user}“{reason}", { user: a.username, reason: a.reason ? `: ${a.reason}` : "" }) : a.worker ? tr("Worker {worker}", { worker: a.worker }) : "",
  }));
}

// ---------------------------------------------------------------- Blöcke und Auszahlung
export interface BlockRow {
  hash: string; hashShort: string; height: string; status: Label; found: string; worker: string; reward: string; confirmations: string;
  payout: Label; maturity: string; reason: string; address: string; timeline: Array<{ time: string; status: string; note: string }>;
}

export function maturityText(b: Pick<Block, "payout_status" | "blocks_to_maturity" | "confirmations" | "maturity_confirmations">): string {
  if (b.payout_status === "mature") return tr("Reif, auszahlbar");
  if (b.payout_status === "immature") return tr("Noch {n} Blöcke ({c} von {m} Bestätigungen)", { n: formatNumber(b.blocks_to_maturity), c: formatNumber(b.confirmations), m: formatNumber(b.maturity_confirmations) });
  return DASH;
}

export function blockRows(blocks: Block[]): BlockRow[] {
  return blocks.map((b) => ({
    hash: b.hash, hashShort: shortHash(b.hash, 10, 8), height: formatNumber(b.height), status: labelOf(BLOCK_STATUS, b.status), found: formatTime(b.found_at),
    worker: b.worker ?? DASH, reward: formatXec(b.reward_units), confirmations: b.confirmations != null && b.confirmations >= 0 ? formatNumber(b.confirmations) : DASH,
    payout: labelOf(PAYOUT_STATUS, b.payout_status), maturity: maturityText(b), reason: b.reject_reason ?? "", address: b.payout_address ?? DASH,
    timeline: (b.history ?? []).map(([t, s, note]) => ({ time: formatTime(t), status: labelOf(BLOCK_STATUS, s).text, note })),
  }));
}

export interface WalletView { configured: boolean; address: string; kindText: string; network: string; explanation: string; last: BlockRow | null }
const KIND_TEXT: Record<string, string> = { p2pkh: "eCash-Adresse, beginnt mit q (P2PKH)", p2sh: "eCash-Adresse, beginnt mit p (P2SH)" };
const NETWORK_TEXT: Record<string, string> = { main: "Mainnet", test: "Testnet", regtest: "Regtest" };

export function walletView(payout: PayoutInfo | null, lastBlock: Block | null): WalletView {
  const p = payout;
  return {
    configured: !!p?.configured, address: p?.address ?? "", kindText: p?.kind ? tr(KIND_TEXT[p.kind] ?? p.kind) : DASH, network: tr(NETWORK_TEXT[p?.network ?? ""] ?? (p?.network ?? DASH)),
    explanation: tr("Die Blockbelohnung wird direkt an diese Adresse gezahlt. Der Pool kennt keine privaten Schlüssel, die Wallet bleibt allein bei dir. Eine Auszahlung gilt erst als möglich, wenn die Node den Block angenommen hat, und als reif nach 101 Bestätigungen (Mainnet)."),
    last: lastBlock ? (blockRows([lastBlock])[0] ?? null) : null,
  };
}
