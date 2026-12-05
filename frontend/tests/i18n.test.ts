import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { EN } from "../src/lib/en.ts";
import { getLang, setLang, tr } from "../src/lib/i18n.ts";
import { formatAgo, formatDifficulty, formatDuration, formatNumber, formatXec } from "../src/lib/format.ts";
import { nodeView } from "../src/lib/viewmodels.ts";
import { COIN } from "../src/lib/coin.ts";

// Woerter, die in beiden Sprachen gleich lauten und deshalb keinen Eintrag brauchen.
const SAME = new Set(["Live", "Worker", "Hash", "Info", "Debug", "Port", "IP", "Job", "Start", "Status", "Difficulty", "Hashrate", "Shares", "Mainnet", "Testnet", "Regtest", "Online", "Offline", "Name", "Version", "Details", "Minimum", "Maximum", "Nonce"]);
const here = new URL("..", import.meta.url).pathname;
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => { const p = join(dir, f); return statSync(p).isDirectory() ? files(p) : /\.(ts|tsx)$/.test(f) && f !== "en.ts" ? [p] : []; });
}

test("jeder Text in tr(\"…\") hat eine englische Uebersetzung", () => {
  const missing: string[] = [];
  for (const f of files(join(here, "src"))) {
    const src = readFileSync(f, "utf8");
    for (const m of src.matchAll(/\btr\(\s*"((?:[^"\\]|\\.)*)"/g)) {
      const key = (m[1] ?? "").replace(/\\"/g, '"');
      if (!(key in EN) && !SAME.has(key)) missing.push(`${f.replace(here, "")}: ${key}`);
    }
  }
  assert.deepEqual(missing, []);
});

test("Platzhalter stimmen in Deutsch und Englisch ueberein", () => {
  const ph = (s: string) => (s.match(/\{\w+\}/g) ?? []).sort().join(",");
  for (const [de, en] of Object.entries(EN)) assert.equal(ph(en), ph(de), `Platzhalter weichen ab: ${de}`);
});

test("tr: Deutsch ist der Standard, Englisch nach Umschalten, unbekannte Texte bleiben deutsch", () => {
  assert.equal(getLang(), "de");
  assert.equal(tr("Übersicht"), "Übersicht");
  setLang("en");
  try {
    assert.equal(tr("Übersicht"), "Overview");
    assert.equal(tr("von {worker}", { worker: "rig1" }), "by rig1");
    assert.equal(tr("Dieser Text ist unbekannt"), "Dieser Text ist unbekannt");
  } finally { setLang("de"); }
});

test("Zahlen, Zeit und Text folgen der Sprache", () => {
  setLang("en");
  try {
    assert.equal(formatNumber(1234567), "1,234,567");
    assert.equal(formatDifficulty(2.5), "2.5");
    assert.equal(formatDuration(3700), "1 h 1 min");
    assert.equal(formatAgo(90), "1 min 30 s ago");
    assert.equal(formatXec(150), "1.5 XEC");
    const v = nodeView(null);
    assert.equal(v.status.text, "Unknown");
    assert.ok(tr(COIN.payoutHelp).startsWith("Form: CashAddr with prefix"));
  } finally { setLang("de"); }
  assert.equal(formatNumber(1234567), "1.234.567");
  assert.equal(formatXec(150), "1,5 XEC");
  assert.equal(formatAgo(90), "vor 1 Min 30 s");
});

test("Beschriftungen aus Datentabellen (Einstellungen, Zustaende, Fehler, Coin-Texte) sind uebersetzt", async () => {
  const { FIELD_META, GROUPS, CHOICE_LABELS } = await import("../src/lib/settingsmeta.ts");
  const L = await import("../src/lib/labels.ts");
  const { WINDOW_LABELS } = await import("../src/lib/viewmodels.ts");
  const texts: string[] = [];
  for (const m of Object.values(FIELD_META)) texts.push(m.label, ...(m.help ? [m.help] : []), ...(m.unit ? [m.unit] : []));
  for (const g of GROUPS) texts.push(g.title, ...(g.description ? [g.description] : []));
  for (const c of Object.values(CHOICE_LABELS)) texts.push(...Object.values(c));
  for (const map of [L.NODE_STATE, L.MINER_STATUS, L.BLOCK_STATUS, L.PAYOUT_STATUS, L.SHARE_STATUS, L.REJECT_REASON, L.DIFFICULTY_REASON, L.DISCONNECT_REASON, L.ATTEMPT_OUTCOME]) texts.push(...Object.values(map).map((l) => l.text));
  texts.push(...Object.values(L.KNOWN_ERRORS), ...WINDOW_LABELS.map(([, l]) => l), ...Object.values(COIN));
  const missing = [...new Set(texts)].filter((t) => t && !(t in EN) && !SAME.has(t) && !/^(…|[^A-Za-zÄÖÜäöü]*)$/.test(t) && t !== COIN.name && t !== COIN.addressExample && t !== "×" && t !== "s" && t !== "MB");
  assert.deepEqual(missing, []);
});
