import test from "node:test";
import assert from "node:assert/strict";
import { DASH } from "../src/lib/format.ts";
import { attemptRows, blockRows, blockedReasonText, hashrateText, maturityText, minerRows, nodeView, poolView, walletView } from "../src/lib/viewmodels.ts";
import type { Block, NodeInfo, WindowEntry } from "../src/lib/types.ts";
import { fx } from "./fixtures.ts";

const card = (cards: Array<{ key: string }>, key: string) => cards.find((c) => c.key === key) as { key: string; label: string; value: string; hint?: string; title?: string; tone?: string };

test("Node (Echtdaten): Status, Belohnung, Target aus der Vorlage", () => {
  const n = fx.node();
  const v = nodeView(n);
  assert.deepEqual(v.status, { text: "Synchron", tone: "ok" });
  assert.equal(card(v.cards, "reward").value, "3.125.000 XEC");
  assert.equal(card(v.cards, "share").value, "2.562.500 XEC");
  assert.match(card(v.cards, "share").hint ?? "", /Miner Fund 250.000 XEC, Staking 312.500 XEC/);
  assert.equal(card(v.cards, "bestdiff").label, "Beste Difficulty seit letztem Block");
  assert.ok(card(v.cards, "bestdiff").hint?.includes("rig1"));
  assert.equal(v.cards.some((c) => c.key === "height"), false);
  assert.equal(card(v.cards, "peers").value, "3");
  assert.equal(card(v.cards, "ready").value, "Ja");
  assert.equal(v.cards.length, 12);
});
test("Node: Difficulty des LETZTEN Blocks wird nie als Target des naechsten ausgegeben", () => {
  const v = nodeView({ ...fx.node(), next_target: "00000000ffff" + "0".repeat(52), next_bits: "1d00ffff", difficulty_tip: 7.25 });
  const diff = card(v.cards, "difficulty");
  const target = card(v.cards, "target");
  assert.match(diff.hint ?? "", /nicht das Ziel des nächsten Blocks/);
  assert.equal(diff.value, "7,25");
  assert.equal(target.title, "00000000ffff" + "0".repeat(52));
  assert.match(target.hint ?? "", /bits 1d00ffff/);
  assert.match(target.label, /nächster Block/);
  const without = nodeView({ ...fx.node(), next_target: null, next_bits: null });
  assert.equal(card(without.cards, "target").value, DASH);
  assert.match(card(without.cards, "target").hint ?? "", /wartet auf eine Blockvorlage/);
});
test("Node: Netzwerk-Hashrate ist als Schaetzung gekennzeichnet", () => {
  assert.match(card(nodeView(fx.node()).cards, "nethash").hint ?? "", /Schätzung/);
});
test("Node: Hinweisbanner je Zustand", () => {
  const base = { ...fx.node(), tip_age_seconds: 60 };
  const b = (o: Partial<NodeInfo>) => nodeView({ ...base, ...o }).banner;
  assert.equal(b({}), null);
  assert.deepEqual(b({ state: "offline", message: "cannot reach node" })?.tone, "bad");
  assert.match(b({ state: "offline", message: "cannot reach node" })!.text, /cannot reach node/);
  assert.equal(b({ state: "auth_error" })?.tone, "bad");
  assert.equal(b({ state: "starting" })?.tone, "warn");
  assert.match(b({ state: "syncing", sync_percent_estimate: 42.5 })!.text, /42,5 %/);
  assert.equal(b({ state: "no_peers" })?.tone, "warn");
  assert.match(b({ tip_age_seconds: 3 * 3600 })!.text, /älter als 2 Stunden/);
  assert.equal(nodeView(null).cards.length, 0);
});
test("Node: Warnungen und nicht abrufbare Angaben", () => {
  const v = nodeView({ ...fx.node(), warnings: "Fork erkannt", degraded: ["getmininginfo"] });
  assert.deepEqual(v.warnings, ["Fork erkannt", "Nicht abrufbar: getmininginfo"]);
  assert.deepEqual(nodeView(fx.node()).warnings, []);
});

test("Hashrate-Text: keine Zahl bei zu wenigen Shares, Hinweis bei Unsicherheit", () => {
  const e = (o: Partial<WindowEntry>): WindowEntry => ({ window: 300, hashrate: null, shares: 0, rel_error: null, partial: false, reliable: false, ...o });
  assert.deepEqual(hashrateText(e({ shares: 1, partial: true })), { text: DASH, note: "zu wenige Shares (1)" });
  assert.deepEqual(hashrateText(e({ partial: true })), { text: DASH, note: "noch nicht genug Beobachtungszeit" });
  assert.deepEqual(hashrateText(e({})), { text: DASH, note: "keine Daten" });
  assert.deepEqual(hashrateText(e({ hashrate: 1.2e12, shares: 4, rel_error: 0.5 })), { text: "1,20 TH/s", note: "unsicher ±50 %" });
  assert.deepEqual(hashrateText(e({ hashrate: 1e12, shares: 40, rel_error: 0.16, reliable: true, partial: true })), { text: "1,00 TH/s", note: "Fenster noch nicht voll" });
  assert.deepEqual(hashrateText(undefined), { text: DASH, note: "" });
});

test("Pool (Echtdaten): Status, Karten, Fenster", () => {
  const v = poolView(fx.pool());
  assert.deepEqual(v.status, { text: "Läuft", tone: "ok" });
  assert.equal(v.banner, null);
  assert.equal(card(v.cards, "miners").value, "1 online");
  assert.match(card(v.cards, "miners").hint ?? "", /1 offline/);
  assert.match(card(v.cards, "hashrate").hint ?? "", /Schätzung aus Shares/);
  assert.equal(card(v.cards, "rejected").tone, "warn");                       // 3 von 4 abgelehnt
  assert.equal(card(v.cards, "blocks").value, "1");
  assert.equal(v.hashrates.map((h) => h.key).join(","), "1m,5m,15m,1h,24h");
  assert.equal(poolView(null).cards.length, 0);
});
test("Pool: ohne Auszahladresse wird der Grund erklaert", () => {
  const p = fx.pool();
  p.status.mining_blocked_reason = "no payout address configured";
  const v = poolView(p);
  assert.deepEqual(v.status, { text: "Läuft, gibt keine Jobs aus", tone: "warn" });
  assert.match(v.banner!.text, /keine Auszahlungsadresse/);
  assert.equal(blockedReasonText("waiting for a block template from the node"), "Der Pool wartet auf eine Blockvorlage der Node.");
  assert.match(blockedReasonText("irgendwas")!, /irgendwas/);
  assert.equal(blockedReasonText(null), null);
  p.status.running = false;
  assert.deepEqual(poolView(p).status, { text: "Gestoppt", tone: "bad" });
});

test("Miner (Echtdaten): online zuerst, Ablehnungsgruende, Abbruch-Hinweis", () => {
  const rows = minerRows(fx.miners().miners);
  assert.deepEqual(rows.map((r) => [r.worker, r.status.text]), [["rig1", "Online"], ["rig2", "Offline"]]);
  const r1 = rows[0]!, r2 = rows[1]!;
  assert.equal(r1.ip, "127.0.0.1");
  assert.deepEqual(r1.rejectedReasons, [{ text: "Unbekannter Job", count: 3 }]);
  assert.equal(r1.windows.length, 5);
  assert.equal(r1.hashrate, DASH);                                             // erst 1 akzeptierter Share
  assert.equal(r2.connected, DASH);
  assert.equal(r2.dropNote, "zuletzt: Vom Miner beendet");
  assert.equal(r2.drops, "1");
  assert.match(r1.rejectedPct, /75,0 %/);
});
test("Miner: mehrere IPs, fehlende Werte, Sortierung nach Name", () => {
  const base = fx.minerDetail();
  const mk = (worker: string, online: boolean, extra = {}) => ({ ...base, worker, online, status: online ? "online" as const : "offline" as const, ...extra });
  const rows = minerRows([mk("zeta", false), mk("beta", true, { ips: ["10.0.0.1", "10.0.0.2"] }), mk("alpha", true, { accepted: 0, rejected: 0, last_share_ago: null, user_agent: "" })]);
  assert.deepEqual(rows.map((r) => r.worker), ["alpha", "beta", "zeta"]);
  assert.equal(rows[0]!.rejectedPct, DASH);
  assert.equal(rows[0]!.lastShare, "nie");
  assert.equal(rows[0]!.userAgent, DASH);
  assert.equal(rows[1]!.ip, "10.0.0.1, 10.0.0.2");
});
test("Verbindungsversuche", () => {
  const rows = attemptRows([{ time: 1_700_000_000, ip: "1.2.3.4", outcome: "auth_failed", username: "bad name", reason: "invalid worker name" }, { time: 1_700_000_001, ip: null, outcome: "authorized", worker: "rig1" }]);
  assert.equal(rows[0]!.outcome.text, "Anmeldung fehlgeschlagen");
  assert.match(rows[0]!.detail, /bad name/);
  assert.equal(rows[1]!.ip, DASH);
  assert.equal(rows[1]!.detail, "Worker rig1");
});

test("Bloecke (Echtdaten): Status, Reife, Zeitverlauf", () => {
  const rows = blockRows(fx.blocks().blocks);
  const b = rows[0]!;
  assert.equal(b.status.text, "Von der Node akzeptiert");
  assert.equal(b.reward, "3.125.000 XEC");
  assert.equal(b.payout.text, "Noch nicht reif");
  assert.match(b.maturity, /^Noch 100 Blöcke \(1 von 101 Bestätigungen\)$/);
  assert.equal(b.height, "1.000");
  assert.ok(b.timeline.length >= 1);
  assert.equal(b.address.length > 10, true);
});
test("Reife-Text: nie 'bezahlt' vor der Reife", () => {
  const base = fx.blocks().blocks[0]!;
  const mk = (o: Partial<Block>): Block => ({ ...base, ...o });
  assert.equal(maturityText(mk({ payout_status: "none", blocks_to_maturity: null })), DASH);
  assert.match(maturityText(mk({ payout_status: "immature", blocks_to_maturity: 499, confirmations: 2, maturity_confirmations: 501 })), /Noch 499 Blöcke \(2 von 501/);
  assert.equal(maturityText(mk({ payout_status: "mature", blocks_to_maturity: 0 })), "Reif, auszahlbar");
  const rejected = blockRows([mk({ status: "rejected", payout_status: "none", blocks_to_maturity: null, confirmations: null, reject_reason: "CheckBlock failed (-100): bad-cb-amount" })])[0]!;
  assert.deepEqual([rejected.status.tone, rejected.payout.text, rejected.confirmations, rejected.reason], ["bad", "Keine Auszahlung", DASH, "CheckBlock failed (-100): bad-cb-amount"]);
  assert.equal(blockRows([mk({ confirmations: -1 })])[0]!.confirmations, DASH);
});
test("Auszahlung: Adresse, Art, Netz, Erklaerung nennt die Reife von 101 Bestaetigungen", () => {
  const o = fx.overview();
  const w = walletView(o.payout, fx.blocks().blocks[0]!);
  assert.equal(w.configured, true);
  assert.equal(w.address, o.payout.address);
  assert.equal(w.kindText, "eCash-Adresse, beginnt mit q (P2PKH)");
  assert.equal(w.network, "Regtest");
  assert.match(w.explanation, /101 Bestätigungen/);
  assert.match(w.explanation, /keine privaten Schlüssel/);
  assert.equal(w.last?.height, "1.000");
  const none = walletView({ configured: false, address: null, network: "main", kind: null, script_hex: null }, null);
  assert.deepEqual([none.configured, none.address, none.kindText, none.network, none.last], [false, "", DASH, "Mainnet", null]);
});
