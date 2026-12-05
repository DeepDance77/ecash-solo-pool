// API-Client fuer das Backend. fetch und Token-Speicher sind austauschbar (Tests). Ohne Passwort (ab 0.2.0).
import { tr } from "./i18n.ts";
import type {
  ApiErrorBody, Attempt, BackupEntry, BlockDetail, BlocksResponse, ConnectionInfo, DiagnosticStats, DifficultyView, ErrorEntry,
  MinersResponse, Miner, NodeInfo, Overview, PayoutResponse, PoolEvent, PoolInfo, SettingsResponse, ShareDetail, SharesResponse,
  Settings, UpdateSettingsResult,
} from "./types.ts";

export class ApiRequestError extends Error {
  constructor(public status: number, public code: string, message: string, public details?: Record<string, string>) {
    super(message);
    this.name = "ApiRequestError";
  }
}

export interface ApiOptions {
  baseUrl?: string;
  fetch?: typeof fetch;
  timeoutMs?: number;
}
type Query = Record<string, string | number | undefined | null>;

export class ApiClient {
  private readonly base: string;
  private readonly doFetch: typeof fetch;
  constructor(private readonly opts: ApiOptions) {
    this.base = (opts.baseUrl ?? "").replace(/\/$/, "");
    this.doFetch = opts.fetch ?? ((...a) => fetch(...a));
  }

  private async request<T>(method: string, path: string, body?: unknown, query?: Query): Promise<T> {
    let url = this.base + path;
    if (query) {
      const qs = new URLSearchParams();
      for (const [k, v] of Object.entries(query)) if (v !== undefined && v !== null && v !== "") qs.set(k, String(v));
      const s = qs.toString();
      if (s) url += "?" + s;
    }
    const headers: Record<string, string> = { Accept: "application/json" };
    if (body !== undefined) headers["Content-Type"] = "application/json";
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), this.opts.timeoutMs ?? 15000);
    let res: Response;
    try {
      res = await this.doFetch(url, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: ctrl.signal });
    } catch (e) {
      throw e instanceof DOMException && e.name === "AbortError"
        ? new ApiRequestError(0, "timeout", tr("Zeitüberschreitung"))
        : new ApiRequestError(0, "network", "Keine Verbindung zum Pool");
    } finally {
      clearTimeout(timer);
    }
    let data: unknown = null;
    const text = await res.text();
    if (text) {
      try { data = JSON.parse(text); } catch { throw new ApiRequestError(res.status, "bad_response", tr("Unerwartete Antwort")); }
    }
    if (!res.ok) {
      const err = (data ?? {}) as Partial<ApiErrorBody>;
      throw new ApiRequestError(res.status, err.error ?? "http_error", err.message ?? tr("Fehler {status}", { status: res.status }), err.details);
    }
    return data as T;
  }

  private get<T>(path: string, query?: Query) { return this.request<T>("GET", path, undefined, query); }

  // --- Lesen
  overview() { return this.get<Overview>("/api/overview"); }
  node() { return this.get<NodeInfo>("/api/node"); }
  pool() { return this.get<PoolInfo>("/api/pool"); }
  miners() { return this.get<MinersResponse>("/api/miners"); }
  miner(worker: string) { return this.get<Miner>(`/api/miners/${encodeURIComponent(worker)}`); }
  attempts(limit = 50) { return this.get<{ attempts: Attempt[] }>("/api/attempts", { limit }); }
  settings() { return this.get<SettingsResponse>("/api/settings"); }
  payout() { return this.get<PayoutResponse>("/api/payout"); }
  connection() { return this.get<ConnectionInfo>("/api/connection"); }
  blocks(limit = 50, offset = 0) { return this.get<BlocksResponse>("/api/blocks", { limit, offset }); }
  block(hash: string) { return this.get<BlockDetail>(`/api/blocks/${encodeURIComponent(hash)}`); }
  blockDiagnostics(hash: string, withBlockHex = false) { return this.get<Record<string, unknown>>(`/api/blocks/${encodeURIComponent(hash)}/diagnostics`, withBlockHex ? { include_block_hex: 1 } : undefined); }
  shares(q: { limit?: number; offset?: number; status?: string; worker?: string; since?: number } = {}) { return this.get<SharesResponse>("/api/shares", q); }
  share(id: number) { return this.get<ShareDetail>(`/api/shares/${id}`); }
  diagnosticStats() { return this.get<DiagnosticStats>("/api/diagnostics/stats"); }
  difficulty() { return this.get<DifficultyView>("/api/difficulty"); }
  events(q: { limit?: number; level?: string; type?: string } = {}) { return this.get<{ events: PoolEvent[] }>("/api/events", q); }
  errors(limit = 100) { return this.get<{ errors: ErrorEntry[] }>("/api/errors", { limit }); }
  backups() { return this.get<{ backups: BackupEntry[] }>("/api/backups"); }
  exportConfig() { return this.get<Record<string, unknown>>("/api/config/export"); }
  health() { return this.get<{ ok: boolean }>("/api/health"); }

  // --- Schreiben
  updateSettings(settings: Settings, confirmPayout = false) {
    return this.request<UpdateSettingsResult>("PUT", "/api/settings", { settings, confirm_payout: confirmPayout });
  }
  setPayout(address: string, confirm = false) { return this.request<UpdateSettingsResult & PayoutResponse>("PUT", "/api/payout", { address, confirm }); }
  createBackup() { return this.request<{ name: string; size: number }>("POST", "/api/backups"); }
  restoreBackup(name: string) { return this.request<{ restored: string; message: string }>("POST", "/api/backups/restore", { name, confirm: true }); }
  importConfig(config: Record<string, unknown>, confirmPayout = false) {
    return this.request<{ changed: string[]; payout_changed: boolean; restart_required: string[] }>(
      "POST", "/api/config/import", { format: String(config["format"] ?? ""), config, confirm_payout: confirmPayout });
  }
}
