import test from "node:test";
import assert from "node:assert/strict";
import { CHOICE_LABELS, EXCLUDED_KEYS, FIELD_META, GROUPS, buildPatch, parseNumber, restartKeysIn, toDraft, validateDraft } from "../src/lib/settingsmeta.ts";
import { fx } from "./fixtures.ts";

const { settings, schema } = fx.settings();

test("Jede Einstellung des Backends hat genau eine Gruppe und eine deutsche Beschriftung (Drift-Erkennung)", () => {
  const grouped = GROUPS.flatMap((g) => g.keys);
  assert.equal(new Set(grouped).size, grouped.length, "Schluessel doppelt in Gruppen");
  const expected = Object.keys(schema).filter((k) => !EXCLUDED_KEYS.has(k)).sort();
  assert.deepEqual([...grouped].sort(), expected);
  for (const k of expected) assert.ok(FIELD_META[k]?.label, `Beschriftung fehlt: ${k}`);
  for (const [k, sc] of Object.entries(schema)) if (sc.type === "choice") for (const o of sc.options) assert.ok(CHOICE_LABELS[k]?.[o], `Auswahl-Beschriftung fehlt: ${k}=${o}`);
});
test("Die Auszahladresse ist nie Teil des allgemeinen Formulars", () => {
  assert.ok(EXCLUDED_KEYS.has("payout_address"));
  assert.equal("payout_address" in toDraft(settings, schema), false);
  assert.deepEqual(buildPatch(settings, { payout_address: "Pxyz" }, schema), {});
});
test("Zahleneingabe: deutsche Schreibweise", () => {
  const cases: Array<[string, number | null]> = [["1,5", 1.5], ["1.234,5", 1234.5], ["1.5", 1.5], ["1e3", 1000], ["  42 ", 42], ["1.000", 1000], ["", null], ["abc", null], ["1,2,3", null], ["--1", null], ["1e", null], ["Infinity", null]];
  for (const [input, out] of cases) assert.equal(parseNumber(input), out, input);
});
test("Entwurf aus den echten Einstellungen ist gueltig und ergibt keinen Patch", () => {
  const d = toDraft(settings, schema);
  assert.equal(d["stratum_port"], "9877");
  assert.equal(d["start_difficulty"], "256");
  assert.equal(d["diff_mode"], "auto");
  assert.equal(d["store_accepted_shares"], true);
  assert.deepEqual(validateDraft(d, schema), {});
  assert.deepEqual(buildPatch(settings, d, schema), {});
});
test("Pruefung gegen das Schema: Bereiche, Typen, Auswahl, Texte", () => {
  const d = toDraft(settings, schema);
  const bad = { ...d, stratum_port: "0", miner_timeout: "5", max_step: "1", ema_alpha: "abc", min_shares: "2,5", diff_mode: "turbo", coinbase_tag: "ä", pool_hostname: "bad host" };
  const e = validateDraft(bad, schema);
  assert.deepEqual(Object.keys(e).sort(), ["coinbase_tag", "diff_mode", "ema_alpha", "max_step", "min_shares", "miner_timeout", "pool_hostname", "stratum_port"]);
  assert.match(e["stratum_port"]!, /1 bis 65535/);
  assert.match(e["min_shares"]!, /ganze Zahl/);
  assert.equal(validateDraft({ ...d, pool_hostname: "pool.example.org", coinbase_tag: "/x/" }, schema)["pool_hostname"], undefined);
});
test("Querpruefung der Difficulty", () => {
  const d = toDraft(settings, schema);
  assert.match(validateDraft({ ...d, min_difficulty: "100", max_difficulty: "10", start_difficulty: "100" }, schema)["max_difficulty"] ?? "", /Maximum/);
  assert.match(validateDraft({ ...d, start_difficulty: "0,5", min_difficulty: "1" }, schema)["start_difficulty"] ?? "", /Minimum/);
  assert.match(validateDraft({ ...d, start_difficulty: "2000000" }, schema)["start_difficulty"] ?? "", /Maximum/);
  assert.equal(validateDraft({ ...d, start_difficulty: "2000000", unlimited_max_difficulty: true }, schema)["start_difficulty"], undefined);
  assert.equal(validateDraft({ ...d, min_difficulty: "1", max_difficulty: "1", start_difficulty: "1" }, schema)["max_difficulty"], undefined);
});
test("Patch enthaelt nur Geaendertes, in den Typen des Servers", () => {
  const d = { ...toDraft(settings, schema), stratum_port: "4000", start_difficulty: "512,5", diff_mode: "fixed", unlimited_max_difficulty: true, coinbase_tag: "/neu/" };
  assert.deepEqual(buildPatch(settings, d, schema), { stratum_port: 4000, start_difficulty: 512.5, diff_mode: "fixed", unlimited_max_difficulty: true, coinbase_tag: "/neu/" });
  const bad = { ...toDraft(settings, schema), stratum_port: "abc" };
  assert.deepEqual(buildPatch(settings, bad, schema), {});                       // ungueltige Felder werden nie gesendet
});
test("Felder, die einen Neustart brauchen, werden erkannt", () => {
  assert.deepEqual(restartKeysIn({ stratum_port: 1, start_difficulty: 5, node_dbcache_mb: 400 }, schema).sort(), ["node_dbcache_mb", "stratum_port"]);
  assert.deepEqual(restartKeysIn({ miner_timeout: 100 }, schema), []);
});
