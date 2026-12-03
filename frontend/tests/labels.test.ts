import test from "node:test";
import assert from "node:assert/strict";
import { BLOCK_STATUS, DIFFICULTY_REASON, MINER_STATUS, NODE_STATE, PAYOUT_STATUS, REJECT_REASON, SHARE_STATUS, describeError, labelOf } from "../src/lib/labels.ts";

test("bekannte und unbekannte Zustaende", () => {
  assert.deepEqual(labelOf(NODE_STATE, "synced"), { text: "Synchron", tone: "ok" });
  assert.deepEqual(labelOf(NODE_STATE, "mystery"), { text: "mystery", tone: "muted" });
  assert.deepEqual(labelOf(NODE_STATE, null), { text: "—", tone: "muted" });
});
test("jeder Blockstatus des Backends hat eine deutsche Beschriftung", () => {
  const known = ["candidate", "submitted", "node_accepted", "network_confirmed", "mature", "rejected", "inconclusive", "submit_error", "orphaned"];
  for (const s of known) assert.notEqual(BLOCK_STATUS[s]?.text, undefined, s);
});
test("Auszahlungsstatus ist nie 'bezahlt' vor der Reife", () => {
  assert.equal(PAYOUT_STATUS["none"]?.tone, "muted");
  assert.equal(PAYOUT_STATUS["immature"]?.tone, "warn");
  assert.equal(PAYOUT_STATUS["mature"]?.tone, "ok");
});
test("Share-, Ablehnungs-, Miner- und Difficulty-Gruende", () => {
  for (const s of ["accepted", "block_candidate", "rejected", "stale", "duplicate"]) assert.ok(SHARE_STATUS[s], s);
  for (const s of ["low-difficulty", "stale-job", "unknown-job", "duplicate-share", "ntime-out-of-range", "bad-version"]) assert.ok(REJECT_REASON[s], s);
  for (const s of ["online", "offline", "silent"]) assert.ok(MINER_STATUS[s], s);
  for (const s of ["initial", "retarget", "burst", "idle", "config"]) assert.ok(DIFFICULTY_REASON[s], s);
});
test("Fehlertexte: bekannte Codes auf Deutsch, sonst die Meldung des Servers", () => {
  assert.match(describeError("host_not_allowed", "x"), /Hostname/);
  assert.match(describeError("cross_site", "x"), /fremden Webseite/);
  assert.equal(describeError("something_new", "Meldung vom Server"), "Meldung vom Server");
  assert.equal(describeError("something_new", ""), "something_new");
});
