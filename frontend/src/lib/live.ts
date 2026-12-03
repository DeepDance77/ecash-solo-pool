// WebSocket-Verbindung fuer Live-Daten. Ohne Anmeldung. Verbindet sich mit wachsender Wartezeit (und Streuung) neu.
// Bei Close-Code 4403 (Host/Herkunft nicht erlaubt) wird NICHT erneut verbunden.
import type { LiveMessage } from "./types.ts";

export type LiveState = "connecting" | "open" | "closed";

interface SocketLike {
  onopen: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
  onclose: ((ev: { code: number }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  close(): void;
}
export type SocketFactory = (url: string) => SocketLike;

export interface LiveOptions {
  url: string;
  onMessage: (topic: string, data: unknown) => void;
  onState?: (state: LiveState) => void;
  socketFactory?: SocketFactory;
  schedule?: (fn: () => void, ms: number) => () => void;
  random?: () => number;
  minDelayMs?: number;
  maxDelayMs?: number;
}

export function wsUrlFor(loc: { protocol: string; host: string }): string {
  return `${loc.protocol === "https:" ? "wss:" : "ws:"}//${loc.host}/ws`;
}

export function backoffDelay(attempt: number, min: number, max: number, random: () => number): number {
  const base = Math.min(max, min * 2 ** attempt);
  return Math.round(base * (0.8 + 0.4 * random()));
}

export class LiveConnection {
  state: LiveState = "closed";
  private socket: SocketLike | null = null;
  private attempt = 0;
  private cancelTimer: (() => void) | null = null;
  private stopped = true;
  private readonly o: Required<Pick<LiveOptions, "minDelayMs" | "maxDelayMs">> & LiveOptions;

  constructor(opts: LiveOptions) {
    this.o = { minDelayMs: 1000, maxDelayMs: 30000, ...opts };
  }

  private setState(s: LiveState) {
    if (this.state !== s) { this.state = s; this.o.onState?.(s); }
  }

  start(): void {
    if (!this.stopped) return;
    this.stopped = false;
    this.connect();
  }

  stop(): void {
    this.stopped = true;
    this.cancelTimer?.();
    this.cancelTimer = null;
    const s = this.socket;
    this.socket = null;
    if (s) { s.onclose = null; s.onmessage = null; s.onopen = null; s.onerror = null; try { s.close(); } catch { /* schon zu */ } }
    this.setState("closed");
  }

  private connect(): void {
    this.setState("connecting");
    const factory = this.o.socketFactory ?? ((u: string) => new WebSocket(u) as unknown as SocketLike);
    let sock: SocketLike;
    try { sock = factory(this.o.url); } catch { this.scheduleReconnect(); return; }
    this.socket = sock;
    sock.onopen = () => { this.setState("open"); };
    sock.onmessage = (ev) => {
      this.attempt = 0;
      try {
        const msg = JSON.parse(String(ev.data)) as Partial<LiveMessage>;
        if (typeof msg.topic === "string") this.o.onMessage(msg.topic, msg.data);
      } catch { /* ungueltige Nachricht ignorieren */ }
    };
    sock.onerror = () => { /* onclose folgt */ };
    sock.onclose = (ev) => {
      if (this.socket !== sock) return;
      this.socket = null;
      this.setState("closed");
      if (this.stopped) return;
      if (ev.code === 4403) { this.stopped = true; return; }
      this.scheduleReconnect(ev.code === 4429);
    };
  }

  private scheduleReconnect(tooManyClients = false): void {
    if (this.stopped) return;
    const delay = tooManyClients ? this.o.maxDelayMs
      : backoffDelay(this.attempt++, this.o.minDelayMs, this.o.maxDelayMs, this.o.random ?? Math.random);
    const schedule = this.o.schedule ?? ((fn, ms) => { const t = setTimeout(fn, ms); return () => clearTimeout(t); });
    this.cancelTimer = schedule(() => { this.cancelTimer = null; if (!this.stopped) this.connect(); }, delay);
  }
}
