// Datentypen passend zu den Antworten der Backend-API (backend/app/service.py). Felder, die fehlen koennen, sind optional.

export type Tone = "ok" | "warn" | "bad" | "info" | "muted";

export interface WindowEntry {
  window: number; hashrate: number | null; shares: number; rel_error: number | null; partial: boolean; reliable?: boolean;
}
export type WindowKey = "1m" | "5m" | "15m" | "1h" | "24h";
export type HashrateWindows = Record<WindowKey, WindowEntry>;

export interface RoundBest {
  since: number; best_difficulty: number; best_worker: string | null; best_time: number | null;
  block_hash: string | null; prev_best_difficulty: number | null; prev_best_worker: string | null;
}

export interface NodeInfo {
  state: "offline" | "auth_error" | "starting" | "syncing" | "no_peers" | "synced" | string;
  message: string;
  chain: string | null;
  blocks: number | null;
  headers: number | null;
  ibd: boolean | null;
  sync_percent_estimate: number | null;
  sync_blocks_percent: number | null;
  best_hash: string | null;
  tip_time: number | null;
  tip_age_seconds: number | null;
  difficulty_tip: number | null;
  network_hashps: number | null;
  network_ghps: number | null;
  peers: number | null;
  peers_in: number | null;
  peers_out: number | null;
  subversion: string | null;
  fullversion: string | null;
  size_on_disk: number | null;
  warnings: string;
  mining_ready: boolean;
  mining_ready_reason: string;
  next_bits: string | null;
  next_target: string | null;
  next_reward_units: number | null;
  next_miner_units?: number | null;
  next_miner_xec?: string | null;
  next_minerfund_units?: number | null;
  next_staking_units?: number | null;
  next_reward_xec?: string | null;
  template_height?: number | null;
  round_best?: RoundBest | null;
  degraded: string[];
  updated_at: number;
}

export interface TemplateInfo {
  height: number; bits: string; target: string; coinbase_value: number; miner_value: number; minerfund_value: number; staking_value: number; prev_hash: string; transactions: number;
  template_id: string; age_seconds: number | null;
}
export interface ValidatorStats {
  checked: number; accepted: number; rejected: number; stale: number; duplicate: number; reached_network_target: number;
  block_candidates_unhandled: number; reasons: Record<string, number>;
}
export interface PoolStatus {
  running: boolean; uptime: number; mining_blocked_reason: string | null; stratum_port: number | null;
  template: TemplateInfo | null; template_manager?: Record<string, number>; current_job: string | null;
  validator: ValidatorStats | null; submitter: Record<string, number> | null;
  vardiff: { mode: string; sessions: number } | null; storage?: Record<string, number>; websocket_clients: number;
  payout_configured: boolean; network: string;
}
export interface Totals {
  miners_total: number; miners_online: number; miners_offline: number; miners_silent: number; accepted: number; rejected: number;
  stale: number; block_candidates: number; blocks_accepted: number; hashrate: HashrateWindows; hashrate_is_estimate: boolean;
  dropped_miners: number;
}
export interface BlockSummary { by_status: Record<string, number>; total: number; last: Block | null }
export interface PoolInfo { status: PoolStatus; totals: Totals; stratum_port: number; blocks: BlockSummary }
export interface PayoutInfo { configured: boolean; address: string | null; network: string; kind: string | null; script_hex: string | null }
export interface Overview { time: number; node: NodeInfo; pool: PoolInfo; payout: PayoutInfo }

export interface Miner {
  worker: string; address: string | null; ip: string | null; ips: string[]; status: "online" | "offline" | "silent"; online: boolean;
  sessions: number; user_agent: string; connected_for: number | null; online_seconds: number; first_seen: number; last_seen: number;
  connects: number; disconnects: number; abnormal_disconnects: number; last_connect_at: number | null; last_disconnect_at: number | null;
  last_disconnect_reason: string | null; last_attempt_at: number | null; accepted: number; rejected: number; stale: number;
  duplicates: number; rejected_by_reason: Record<string, number>; block_candidates: number; blocks_accepted: number;
  last_share_at: number | null; last_share_ago: number | null; best_share_difficulty: number; share_difficulty: number | null;
  hashrate: HashrateWindows; hashrate_current: number | null; hashrate_average: number | null; hashrate_is_estimate: boolean;
}
export interface MinersResponse { miners: Miner[]; totals: Totals }
export interface Attempt { time: number; ip: string | null; outcome: string; username?: string; reason?: string; worker?: string }

export interface Block {
  hash: string; height: number; prev_hash: string | null; found_at: number; worker: string | null; template_id: string | null;
  reward_units: number | null; reward_xec: string | null; payout_address: string | null; status: string; submit_result: string | null;
  reject_reason: string | null; rpc_code: number | null; confirmations: number | null; submit_attempts: number; updated_at: number;
  payout_status: "none" | "immature" | "mature"; history: Array<[number, string, string]>; blocks_to_maturity: number | null;
  maturity_confirmations: number;
}
export interface BlocksResponse { blocks: Block[]; total: number; summary: BlockSummary }
export interface BlockDetail extends Block {
  events: Array<{ time: number; type: string; status: string | null; note: string | null }>; header_hex: string | null; has_block_hex: boolean;
}

export type SettingValue = string | number | boolean | null;
export type Settings = Record<string, SettingValue>;
export type SchemaEntry =
  | { type: "integer" | "number"; min: number; max: number; default: SettingValue; restart: boolean }
  | { type: "boolean"; default: SettingValue; restart: boolean }
  | { type: "choice"; options: string[]; default: SettingValue; restart: boolean }
  | { type: "text"; max_length: number; pattern: string; default: SettingValue; restart: boolean }
  | { type: "address"; nullable: boolean; default: SettingValue; restart: boolean };
export interface SettingsResponse { version?: string; settings: Settings; restart_required_keys: string[]; schema: Record<string, SchemaEntry>; payout: PayoutInfo }
export interface UpdateSettingsResult {
  changed: string[]; restart_required: string[]; payout_changed: boolean; applied: { applied?: string[]; restart_required?: string[] };
  settings: Settings; payout: PayoutInfo;
}
export interface PayoutResponse extends PayoutInfo { history: Array<{ id: number; changed_at: number; address: string; previous_address: string | null;
  network: string; kind: string; script_hex: string; node_confirmed: number; changed_by: string | null }>; note: string }

export interface ConnectionInfo {
  stratum_port: number; recommended_host: string | null; candidates: Array<{ source: string; host: string; scope: string; note?: string }>;
  interfaces: Array<{ ifname: string; ip: string; scope: string }>; stratum_url: string; username: string; username_template: string;
  password: string; public_ip: string | null; public_ip_note: string | null; router_hint: string; payout_configured: boolean;
  miner_config: { url: string; host: string; port: number; user: string; password: string; text: string };
}

export interface ShareRow {
  id: number; time: number; worker: string | null; session: string | null; ip: string | null; job_id: string | null; height: number | null;
  difficulty: number | null; credited_difficulty: number | null; nonce: number | null; ntime: number | null; hash: string | null;
  status: string; reason: string; meets_share_target: number | null; meets_network_target: number | null;
}
export interface ShareDetail extends ShareRow {
  template_id: string | null; extranonce1: string | null; extranonce2: string | null; version: number | null; version_bits: number | null;
  header_hex: string | null; share_target: string | null; network_target: string | null;
}
export interface SharesResponse { shares: ShareRow[]; total: number }
export interface DiagnosticStats {
  stored: {
    checked: number; accepted: number; rejected: number; by_status: Record<string, number>; rejected_by_reason: Record<string, number>;
    reached_network_target: number; block_candidates: number; blocks_submitted: number; blocks_accepted: number; blocks_rejected: number;
    blocks_by_status: Record<string, number>; note: string;
  };
  since_start: ValidatorStats | null; block_submitter: Record<string, number> | null;
}
export interface DifficultyChange { id: number; time: number; session: string | null; worker: string | null; ip: string | null; old: number | null;
  new: number; reason: string; hashrate: number | null }
export interface DifficultyView {
  settings: Record<string, SettingValue>; recent_changes: DifficultyChange[];
  miners: Array<{ worker: string; share_difficulty: number | null; hashrate_current: number | null }>;
}
export interface PoolEvent { id: number; time: number; level: string; type: string; message: string | null; data: string | null }
export interface ErrorEntry { id: number; time: number; source: string; message: string; detail: string | null }
export interface BackupEntry { name: string; size: number; created: number }
export interface ApiErrorBody { error: string; message: string; details?: Record<string, string> }
export interface LiveMessage { topic: string; data: unknown }
