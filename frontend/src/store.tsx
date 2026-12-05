// Anwendungszustand: Uebersichtsdaten (Live per WebSocket, Ersatz per Abfrage) und der API-Client.
import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ApiClient, ApiRequestError } from "./lib/api.ts";
import { LiveConnection, wsUrlFor, type LiveState } from "./lib/live.ts";
import type { Overview } from "./lib/types.ts";
import { tr } from "./lib/i18n.ts";

export interface AppState {
  api: ApiClient;
  overview: Overview | null;
  overviewError: string | null;
  live: LiveState;
  /** Zaehler, der bei jedem Block- oder Ereignis-Push steigt; Ansichten laden dann ihre Listen neu. */
  pushTick: number;
  refreshOverview(): Promise<void>;
}

const Ctx = createContext<AppState | null>(null);
export function useApp(): AppState {
  const v = useContext(Ctx);
  if (!v) throw new Error("AppProvider fehlt");
  return v;
}

export function AppProvider({ children, baseUrl = "" }: { children: ReactNode; baseUrl?: string }) {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [live, setLive] = useState<LiveState>("closed");
  const [pushTick, setPushTick] = useState(0);
  const api = useMemo(() => new ApiClient({ baseUrl }), [baseUrl]);

  const refreshOverview = useCallback(async () => {
    try { setOverview(await api.overview()); setOverviewError(null); }
    catch (e) { setOverviewError(e instanceof ApiRequestError ? e.message : tr("Fehler beim Laden")); }
  }, [api]);

  // Live-Daten; solange die Verbindung nicht offen ist, wird zusaetzlich alle 10 Sekunden abgefragt.
  useEffect(() => {
    void refreshOverview();
    const conn = new LiveConnection({
      url: wsUrlFor(window.location), onState: setLive,
      onMessage: (topic, data) => {
        if (topic === "overview") { setOverview(data as Overview); setOverviewError(null); }
        else if (topic === "block" || topic === "event") setPushTick((n) => n + 1);
      },
    });
    conn.start();
    return () => conn.stop();
  }, [refreshOverview]);
  useEffect(() => {
    if (live === "open") return;
    const t = setInterval(() => { void refreshOverview(); }, 10000);
    return () => clearInterval(t);
  }, [live, refreshOverview]);

  const value: AppState = { api, overview, overviewError, live, pushTick, refreshOverview };
  return createElement(Ctx.Provider, { value }, children);
}

/** Laedt Daten einmal und danach bei jedem Push oder alle `everyMs`. Fehler bleiben als Text, die letzten Daten bleiben sichtbar. */
export function useLoad<T>(load: () => Promise<T>, deps: readonly unknown[], everyMs = 15000): { data: T | null; error: string | null; reload(): void } {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [n, setN] = useState(0);
  const { pushTick } = useApp();
  const loadRef = useRef(load);
  loadRef.current = load;
  useEffect(() => {
    let alive = true;
    const run = async () => {
      try { const r = await loadRef.current(); if (alive) { setData(r); setError(null); } }
      catch (e) { if (alive) setError(e instanceof ApiRequestError ? e.message : tr("Fehler beim Laden")); }
    };
    void run();
    const t = everyMs > 0 ? setInterval(() => { void run(); }, everyMs) : null;
    return () => { alive = false; if (t) clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [n, pushTick, everyMs, ...deps]);
  return { data, error, reload: () => setN((x) => x + 1) };
}
