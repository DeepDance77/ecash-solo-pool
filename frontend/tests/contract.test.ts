// Vertragstest: TypeScript-Typen <-> Schluessellisten <-> echte Backend-Antworten. Faellt aus, sobald eine Seite sich aendert.
import test from "node:test";
import assert from "node:assert/strict";
import type { Block, BlockDetail, ConnectionInfo, DiagnosticStats, Miner, NodeInfo, PayoutInfo, PoolStatus, ShareDetail, ShareRow, TemplateInfo, Totals, ValidatorStats, WindowEntry } from "../src/lib/types.ts";
import { fx } from "./fixtures.ts";

/** Uebersetzungszeit-Pruefung: Die Liste muss GENAU alle Schluessel des Typs enthalten (sonst Fehler beim Typcheck). */
function keys<T>() {
  return <const K extends readonly (keyof T)[]>(list: K & ([Exclude<keyof T, K[number]>] extends [never] ? unknown : never)) => list as readonly string[];
}
const NODE = keys<NodeInfo>()(["state", "message", "chain", "blocks", "headers", "ibd", "sync_percent_estimate", "sync_blocks_percent", "best_hash", "tip_time", "tip_age_seconds", "difficulty_tip", "network_hashps", "network_ghps", "peers", "peers_in", "peers_out", "subversion", "fullversion", "size_on_disk", "warnings", "mining_ready", "mining_ready_reason", "next_bits", "next_target", "next_reward_units", "next_reward_xec", "next_miner_units", "next_miner_xec", "next_minerfund_units", "next_staking_units", "template_height", "round_best", "degraded", "updated_at"]);
const MINER = keys<Miner>()(["worker", "address", "ip", "ips", "status", "online", "sessions", "user_agent", "connected_for", "online_seconds", "first_seen", "last_seen", "connects", "disconnects", "abnormal_disconnects", "last_connect_at", "last_disconnect_at", "last_disconnect_reason", "last_attempt_at", "accepted", "rejected", "stale", "duplicates", "rejected_by_reason", "block_candidates", "blocks_accepted", "last_share_at", "last_share_ago", "best_share_difficulty", "share_difficulty", "hashrate", "hashrate_current", "hashrate_average", "hashrate_is_estimate"]);
const WINDOW = keys<WindowEntry>()(["window", "hashrate", "shares", "rel_error", "partial", "reliable"]);
const TOTALS = keys<Totals>()(["miners_total", "miners_online", "miners_offline", "miners_silent", "accepted", "rejected", "stale", "block_candidates", "blocks_accepted", "hashrate", "hashrate_is_estimate", "dropped_miners"]);
const BLOCK = keys<Block>()(["hash", "height", "prev_hash", "found_at", "worker", "template_id", "reward_units", "reward_xec", "payout_address", "status", "submit_result", "reject_reason", "rpc_code", "confirmations", "submit_attempts", "updated_at", "payout_status", "history", "blocks_to_maturity", "maturity_confirmations"]);
const BLOCK_DETAIL_EXTRA = ["events", "header_hex", "has_block_hex"];
const POOL_STATUS = keys<PoolStatus>()(["running", "uptime", "mining_blocked_reason", "stratum_port", "template", "template_manager", "current_job", "validator", "submitter", "vardiff", "storage", "websocket_clients", "payout_configured", "network"]);
const TEMPLATE = keys<TemplateInfo>()(["height", "bits", "target", "coinbase_value", "miner_value", "minerfund_value", "staking_value", "prev_hash", "transactions", "template_id", "age_seconds"]);
const VALIDATOR = keys<ValidatorStats>()(["checked", "accepted", "rejected", "stale", "duplicate", "reached_network_target", "block_candidates_unhandled", "reasons"]);
const PAYOUT = keys<PayoutInfo>()(["configured", "address", "network", "kind", "script_hex"]);
const CONNECTION = keys<ConnectionInfo>()(["stratum_port", "recommended_host", "candidates", "interfaces", "stratum_url", "username", "username_template", "password", "public_ip", "public_ip_note", "router_hint", "payout_configured", "miner_config"]);
const SHARE = keys<ShareRow>()(["id", "time", "worker", "session", "ip", "job_id", "height", "difficulty", "credited_difficulty", "nonce", "ntime", "hash", "status", "reason", "meets_share_target", "meets_network_target"]);
const SHARE_DETAIL = keys<ShareDetail>()([...(SHARE as unknown as Array<keyof ShareRow>), "template_id", "extranonce1", "extranonce2", "version", "version_bits", "header_hex", "share_target", "network_target"]);
const DIAG = keys<DiagnosticStats>()(["stored", "since_start", "block_submitter"]);
void ({} as BlockDetail);

function same(name: string, obj: object, expected: readonly string[], ignore: string[] = []) {
  const have = Object.keys(obj).filter((k) => !ignore.includes(k)).sort();
  assert.deepEqual(have, [...expected].sort(), `${name}: Schluessel von Backend und Frontend-Typ weichen ab`);
}

test("Node-Antwort entspricht dem Typ NodeInfo", () => same("node", fx.node(), NODE));
test("Miner-Antwort entspricht dem Typ Miner, Hashrate-Fenster dem Typ WindowEntry", () => {
  const m = fx.minerDetail();
  same("miner", m, MINER);
  for (const k of ["1m", "5m", "15m", "1h", "24h"]) same(`window ${k}`, (m.hashrate as unknown as Record<string, object>)[k]!, WINDOW);
});
test("Totals und Pool-Status entsprechen den Typen", () => {
  const miners = fx.miners();
  same("totals", miners.totals, TOTALS);
  const p = fx.pool();
  same("pool.totals", p.totals, TOTALS);
  same("pool.status", p.status, POOL_STATUS);
  same("template", p.status.template!, TEMPLATE);
  same("validator", p.status.validator!, VALIDATOR);
  assert.deepEqual(Object.keys(p).sort(), ["blocks", "status", "stratum_port", "totals"]);
});
test("Block, Blockdetail, Auszahlung, Verbindung", () => {
  same("block", fx.blocks().blocks[0]!, BLOCK);
  same("block detail", fx.blockDetail(), [...BLOCK, ...BLOCK_DETAIL_EXTRA]);
  same("payout", fx.overview().payout, PAYOUT);
  same("connection", fx.connection(), CONNECTION);
  assert.deepEqual(Object.keys(fx.connection().miner_config).sort(), ["host", "password", "port", "text", "url", "user"]);
});
test("Shares und Diagnose", () => {
  same("share", fx.shares().shares[0]!, SHARE);
  same("share detail", fx.shareDetail(), SHARE_DETAIL);
  same("diagnostics", fx.diagnostics(), DIAG);
});
test("Oberste Ebene von Uebersicht und Einstellungen", () => {
  assert.deepEqual(Object.keys(fx.overview()).sort(), ["node", "payout", "pool", "time"]);
  assert.deepEqual(Object.keys(fx.settings()).sort(), ["payout", "restart_required_keys", "schema", "settings"]);
  assert.deepEqual(Object.keys(fx.blocks()).sort(), ["blocks", "summary", "total"]);
});
test("Fixtures enthalten Realdaten (Block, Miner online und offline, abgelehnte Shares)", () => {
  const b = fx.blocks().blocks[0]!;
  assert.equal(b.status, "node_accepted");
  assert.equal(b.payout_status, "immature");
  const rows = fx.miners().miners;
  assert.deepEqual(rows.map((m) => [m.worker, m.status]), [["rig1", "online"], ["rig2", "offline"]]);
  assert.ok(fx.miners().miners[0]!.rejected >= 3);
});
