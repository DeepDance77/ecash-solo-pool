import test from "node:test";
import assert from "node:assert/strict";
import { LiveConnection, backoffDelay, wsUrlFor, type LiveState } from "../src/lib/live.ts";

class FakeSocket {
  static all: FakeSocket[] = [];
  onopen: ((e: unknown) => void) | null = null;
  onmessage: ((e: { data: unknown }) => void) | null = null;
  onclose: ((e: { code: number }) => void) | null = null;
  onerror: ((e: unknown) => void) | null = null;
  sent: string[] = [];
  closed = false;
  constructor(public url: string) { FakeSocket.all.push(this); }
  send(d: string) { this.sent.push(d); }
  close() { this.closed = true; }
  open() { this.onopen?.({}); }
  message(o: unknown) { this.onmessage?.({ data: typeof o === "string" ? o : JSON.stringify(o) }); }
  drop(code = 1006) { this.onclose?.({ code }); }
}

function setup() {
  FakeSocket.all = [];
  const timers: Array<{ fn: () => void; ms: number; cancelled: boolean }> = [];
  const states: LiveState[] = [];
  const messages: Array<[string, unknown]> = [];
  const live = new LiveConnection({
    url: "ws://x/ws", onMessage: (t, d) => messages.push([t, d]), onState: (s) => states.push(s),
    socketFactory: (u) => new FakeSocket(u) as never, random: () => 0.5,
    schedule: (fn, ms) => { const t = { fn, ms, cancelled: false }; timers.push(t); return () => { t.cancelled = true; }; },
  });
  return { live, timers, states, messages };
}
const last = () => FakeSocket.all[FakeSocket.all.length - 1]!;

test("URL: ws bei http, wss bei https", () => {
  assert.equal(wsUrlFor({ protocol: "http:", host: "pool.lan:8781" }), "ws://pool.lan:8781/ws");
  assert.equal(wsUrlFor({ protocol: "https:", host: "pool.example.org" }), "wss://pool.example.org/ws");
});
test("verbindet ohne Anmeldung und sendet nichts", () => {
  const { live, states } = setup();
  live.start();
  assert.deepEqual(states, ["connecting"]);
  last().open();
  assert.equal(last().sent.length, 0);
  assert.deepEqual(states, ["connecting", "open"]);
});
test("Nachrichten werden verteilt, kaputte ignoriert", () => {
  const { live, messages } = setup();
  live.start(); last().open();
  last().message({ topic: "overview", data: { a: 1 } });
  last().message("kein json");
  last().message({ ohne: "topic" });
  last().message({ topic: "block", data: 5 });
  assert.deepEqual(messages, [["overview", { a: 1 }], ["block", 5]]);
});
test("Verbindungsabbruch fuehrt zu Wiederverbindung mit wachsender Wartezeit, Erfolg setzt zurueck", () => {
  const { live, timers } = setup();
  live.start(); last().open();
  last().drop(); assert.equal(timers.length, 1); assert.equal(timers[0]!.ms, 1000);
  timers[0]!.fn(); assert.equal(FakeSocket.all.length, 2);
  last().drop(); assert.equal(timers[1]!.ms, 2000);
  timers[1]!.fn(); last().drop(); assert.equal(timers[2]!.ms, 4000);
  timers[2]!.fn(); last().open(); last().message({ topic: "t", data: 1 });      // Nachricht = erfolgreich
  last().drop(); assert.equal(timers[3]!.ms, 1000);
});
test("Wartezeit ist nach oben begrenzt und hat Streuung", () => {
  assert.equal(backoffDelay(0, 1000, 30000, () => 0.5), 1000);
  assert.equal(backoffDelay(10, 1000, 30000, () => 0.5), 30000);
  assert.equal(backoffDelay(3, 1000, 30000, () => 0), 6400);
  assert.equal(backoffDelay(3, 1000, 30000, () => 1), 9600);
});
test("Close-Code 4403 (Host oder Herkunft nicht erlaubt): kein Wiederverbinden", () => {
  const { live, timers } = setup();
  live.start(); last().open(); last().drop(4403);
  assert.equal(timers.length, 0);
  assert.equal(live.state, "closed");
});
test("Close-Code 4429 (zu viele Clients): lange Wartezeit", () => {
  const { live, timers } = setup();
  live.start(); last().open(); last().drop(4429);
  assert.equal(timers[0]!.ms, 30000);
});
test("stop() beendet alles: Timer abbrechen, Socket schliessen, nicht erneut verbinden", () => {
  const { live, timers, states } = setup();
  live.start(); last().open(); last().drop();
  const sock = last();
  live.stop();
  assert.equal(timers[0]!.cancelled, true);
  live.start(); sock.open();                                  // alter Socket darf nichts mehr bewirken
  live.stop();
  assert.equal(live.state, "closed");
  const n = FakeSocket.all.length;
  sock.drop(); timers[0]!.fn();                               // ein alter, abgebrochener Timer darf nichts mehr ausloesen
  assert.equal(FakeSocket.all.length, n);
  assert.ok(states.includes("closed"));
});
test("doppeltes start() erzeugt keine zweite Verbindung", () => {
  const { live } = setup();
  live.start(); live.start();
  assert.equal(FakeSocket.all.length, 1);
});
test("Fehler beim Erzeugen des Sockets fuehrt zu Wiederholung statt Absturz", () => {
  FakeSocket.all = [];
  const timers: number[] = [];
  const live = new LiveConnection({
    url: "ws://x/ws", onMessage: () => {}, socketFactory: () => { throw new Error("boom"); }, random: () => 0.5,
    schedule: (_fn, ms) => { timers.push(ms); return () => {}; },
  });
  live.start();
  assert.deepEqual(timers, [1000]);
});
