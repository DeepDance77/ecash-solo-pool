import test from "node:test";
import assert from "node:assert/strict";
import { ApiClient, ApiRequestError } from "../src/lib/api.ts";

interface Call { url: string; init: RequestInit }
function client(handler: (url: string, init: RequestInit) => Response | Promise<Response>) {
  const calls: Call[] = [];
  const api = new ApiClient({
    timeoutMs: 200,
    fetch: (async (url: string, init: RequestInit) => { calls.push({ url, init }); return handler(url, init); }) as unknown as typeof fetch,
  });
  return { api, calls };
}
const json = (data: unknown, status = 200) => new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });

test("baut Abfragen ohne leere Werte und sendet keine Anmeldedaten", async () => {
  const { api, calls } = client(() => json({ shares: [], total: 0 }));
  await api.shares({ limit: 5, status: "rejected", worker: undefined, since: 0 });
  const c = calls[0]!;
  assert.equal(c.url, "/api/shares?limit=5&status=rejected&since=0");
  assert.equal((c.init.headers as Record<string, string>)["Authorization"], undefined);
});
test("PUT sendet JSON mit Content-Type; Auszahladresse mit Bestaetigung", async () => {
  const { api, calls } = client(() => json({ changed: [] }));
  await api.setPayout("Pabc", true);
  const c = calls[0]!;
  assert.equal(c.init.method, "PUT");
  assert.equal(c.url, "/api/payout");
  assert.deepEqual(JSON.parse(String(c.init.body)), { address: "Pabc", confirm: true });
  assert.equal((c.init.headers as Record<string, string>)["Content-Type"], "application/json");
  await api.updateSettings({ stratum_port: 4000 });
  assert.deepEqual(JSON.parse(String(calls[1]!.init.body)), { settings: { stratum_port: 4000 }, confirm_payout: false });
});
test("Pfadteile werden kodiert", async () => {
  const { api, calls } = client(() => json({}));
  await api.miner("rig/1 x");
  assert.equal(calls[0]!.url, "/api/miners/rig%2F1%20x");
});
test("Serverfehler werden zu ApiRequestError mit Code, Meldung und Details", async () => {
  const { api } = client(() => json({ error: "invalid_settings", message: "x", details: { stratum_port: "must be between 1 and 65535" } }, 400));
  await assert.rejects(api.updateSettings({ stratum_port: 0 }), (e: unknown) => {
    assert.ok(e instanceof ApiRequestError);
    assert.equal(e.status, 400);
    assert.equal(e.code, "invalid_settings");
    assert.deepEqual(e.details, { stratum_port: "must be between 1 and 65535" });
    return true;
  });
});
test("403 vom Host-/Origin-Schutz wird als Fehler mit Code gemeldet", async () => {
  const { api } = client(() => json({ error: "host_not_allowed", message: "x" }, 403));
  await assert.rejects(api.overview(), { code: "host_not_allowed", status: 403 });
});
test("Netzwerkfehler, Zeitueberschreitung und kaputte Antworten", async () => {
  const net = client(() => { throw new TypeError("fetch failed"); });
  await assert.rejects(net.api.overview(), { code: "network", status: 0 });
  const slow = client((_u, init) => new Promise<Response>((_res, rej) => init.signal?.addEventListener("abort", () => rej(new DOMException("aborted", "AbortError")))));
  await assert.rejects(slow.api.overview(), { code: "timeout" });
  const bad = client(() => new Response("<html>502</html>", { status: 502 }));
  await assert.rejects(bad.api.overview(), { code: "bad_response", status: 502 });
  const empty = client(() => new Response("", { status: 500 }));
  await assert.rejects(empty.api.overview(), { code: "http_error", status: 500 });
});
test("Konfigurations-Import sendet Format, Konfiguration und Bestaetigung", async () => {
  const { api, calls } = client(() => json({ changed: [], payout_changed: false, restart_required: [] }));
  await api.importConfig({ format: "ecash-solo-pool-config", version: 1, settings: {} }, true);
  const body = JSON.parse(String(calls[0]!.init.body));
  assert.equal(body.format, "ecash-solo-pool-config");
  assert.equal(body.confirm_payout, true);
  assert.equal(body.config.version, 1);
});
test("Wiederherstellung sendet immer confirm=true (die Bestaetigung passiert in der Oberflaeche)", async () => {
  const { api, calls } = client(() => json({ restored: "x", message: "m" }));
  await api.restoreBackup("xec-pool-20240101-000000.db");
  assert.deepEqual(JSON.parse(String(calls[0]!.init.body)), { name: "xec-pool-20240101-000000.db", confirm: true });
});

test("Blockdiagnose: Pfad kodiert, Blockkoerper nur auf Wunsch", async () => {
  const { api, calls } = client(() => json({ format: "x" }));
  await api.blockDiagnostics("ab/cd");
  await api.blockDiagnostics("ab", true);
  assert.equal(calls[0]?.url, "/api/blocks/ab%2Fcd/diagnostics");
  assert.equal(calls[1]?.url, "/api/blocks/ab/diagnostics?include_block_hex=1");
});
