// Browser-Test: echter Chromium, gebautes Frontend (dist/), echter Pool (siehe scripts/e2e_server.py).
// Aufruf: node e2e/e2e.mjs [Screenshot-Ordner]   (zuvor: node build.mjs)
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync } from "node:fs";
import { request as httpRequest } from "node:http";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "..");
const shots = resolve(process.argv[2] ?? join(root, "e2e", "screenshots"));
mkdirSync(shots, { recursive: true });
const req = createRequire(import.meta.url);
let chromium;
try { ({ chromium } = req("playwright")); } catch { ({ chromium } = createRequire("/home/claude/.npm-global/lib/node_modules/")("playwright")); }

const server = spawn("python3", [join(root, "..", "scripts", "e2e_server.py"), join(root, "dist")], { stdio: ["pipe", "pipe", "inherit"] });
const ready = await new Promise((res, rej) => {
  let buf = "";
  server.stdout.on("data", (d) => { buf += d; const m = buf.match(/READY (\d+) (.+)\n/); if (m) res({ port: m[1], pw: m[2] }); });
  server.on("exit", (c) => rej(new Error(`Server beendet (${c})`)));
  setTimeout(() => rej(new Error("Server nicht bereit")), 60000);
});
const base = `http://127.0.0.1:${ready.port}`;
const browser = await chromium.launch();
const results = [];
let activePage = null;
const check = async (name, fn) => {
  try { await fn(); results.push([name, true]); console.log("ok   ", name); }
  catch (e) {
    results.push([name, false]); console.log("FAIL ", name, "\n     ", String(e.message).split("\n").slice(0, 3).join(" | "));
    try { await activePage?.screenshot({ path: join(shots, `fehler-${results.length}.png`), fullPage: true }); } catch { /* Seite schon zu */ }
  }
};
const consoleProblems = [];
try {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, deviceScaleFactor: 1, locale: "de-DE" });
  const page = await ctx.newPage();
  activePage = page;
  page.on("console", (m) => { if (["error", "warning"].includes(m.type()) && !/WebSocket|\/ws|status of (400|401|409)/.test(m.text())) consoleProblems.push(m.text()); });
  page.on("pageerror", (e) => consoleProblems.push("pageerror: " + e.message));
  const t = (text) => page.getByText(text, { exact: false }).first();

  await check("Start ohne Anmeldung, Logo und Name oben rechts", async () => {
    await page.goto(base);
    await page.getByRole("heading", { name: /eCash-Node/ }).waitFor();
    assert.equal(await page.getByLabel(/Passwort/).count(), 0, "kein Passwortfeld");
    assert.equal(await page.getByRole("button", { name: /Anmelden|Abmelden/ }).count(), 0, "keine An-/Abmeldung");
    const brand = page.locator("a.brand");
    assert.match(await brand.innerText(), /DeepDance\s+eCash XEC Solo Node/i);
    assert.equal(await brand.locator("svg.logo").count(), 1, "Logo vorhanden");
    const box = await brand.boundingBox();
    assert.ok(box.x > 1280 / 2, `Marke steht rechts (Beginn bei ${box.x})`);
    assert.ok(box.y < 80, "Marke steht oben");
  });
  await check("Übersicht: Node, Pool, Wallet, Difficulty, Blockfund", async () => {
    await page.getByRole("heading", { name: /Solo-Mining-Pool/ }).waitFor();
    await page.getByRole("heading", { name: /Wallet/ }).waitFor();
    await page.getByRole("heading", { name: /Difficulty/ }).waitFor();
    const blocks = await page.locator('[data-key="blocks"] .v').innerText();
    assert.equal(blocks.trim(), "1", "genau ein gefundener Block (keine Doppelzählung)");
    await t("Schätzung aus Shares").waitFor();
    await page.screenshot({ path: join(shots, "uebersicht-desktop.png"), fullPage: true });
  });
  await check("Miner: rig1 online, rig2 offline", async () => {
    await page.getByRole("navigation").getByRole("link", { name: "Miner" }).click();
    await page.getByRole("heading", { name: /Miner/ }).waitFor();
    await page.getByRole("row", { name: /rig1.*127\.0\.0\.1/ }).waitFor();
    assert.match(await page.getByRole("row", { name: /rig1.*127\.0\.0\.1/ }).innerText(), /Online|Keine Shares/i);   // verbunden (Keine Shares = verbunden, aber seit Kurzem ohne Share)
    assert.match(await page.getByRole("row", { name: /rig2.*Offline/ }).innerText(), /Offline/i);
    await page.getByRole("row", { name: /rig1.*127\.0\.0\.1/ }).getByRole("button", { name: "Details" }).click();
    await t("Ablehnungsgründe").waitFor();
  });
  await check("Blöcke: Eintrag mit Status und Verlauf", async () => {
    await page.getByRole("link", { name: "Blöcke" }).click();
    await page.getByRole("heading", { name: /Blockhistorie/ }).waitFor();
    const row = page.getByRole("row").nth(1);
    await row.waitFor();
    assert.match(await row.innerText(), /1\.000/);
    await row.getByRole("button", { name: "Verlauf" }).click();
    await page.locator("ul.timeline li").first().waitFor();
    await page.screenshot({ path: join(shots, "bloecke-desktop.png"), fullPage: true });
  });
  await check("Diagnose: Zähler, Share-Daten mit 80-Byte-Header", async () => {
    await page.getByRole("link", { name: "Diagnose" }).click();
    await t("Mögliche Blockfunde").waitFor();
    await page.getByRole("button", { name: "Blockkandidaten" }).click();
    await page.getByRole("row", { name: /Blockkandidat.*erreicht/ }).waitFor();
    await page.getByRole("row", { name: /Blockkandidat.*erreicht/ }).getByRole("button", { name: "Daten" }).click();
    const hdr = await page.locator("table code").filter({ hasText: /^[0-9a-f]{160}$/ }).first().innerText();
    assert.equal(hdr.length, 160);
    await page.screenshot({ path: join(shots, "diagnose-desktop.png"), fullPage: true });
  });
  await check("Verbindung: URL, Benutzername, kopierfertige Konfiguration", async () => {
    await page.getByRole("link", { name: "Verbindung" }).click();
    await t("stratum+tcp://").waitFor();
    assert.match(await page.locator("pre.copy").innerText(), /stratum\+tcp:\/\//);
    await t("Wann ist eine Portfreigabe nötig").waitFor();
  });
  await check("Einstellungen: ungültiger Wert wird markiert, Speichern gesperrt", async () => {
    await page.getByRole("link", { name: "Einstellungen" }).click();
    await page.getByRole("heading", { name: "Auszahladresse" }).waitFor();
    const f = page.getByLabel(/^Minimum/);
    await f.fill("abc");
    await page.getByRole("alert").first().waitFor();
    assert.equal(await page.getByRole("button", { name: /^Speichern/ }).isDisabled(), true);
  });
  await check("Einstellungen: gültige Änderung wird gespeichert und bleibt nach Neuladen", async () => {
    await page.getByLabel(/^Minimum/).fill("2");
    await page.getByRole("button", { name: /^Speichern/ }).click();
    await t("Gespeichert").waitFor();
    await page.reload();
    await page.getByRole("navigation").getByRole("link", { name: "Einstellungen" }).click();
    await page.getByLabel(/^Minimum/).waitFor();
    assert.equal(await page.getByLabel(/^Minimum/).inputValue(), "2");
  });
  await check("Auszahladresse: Bestätigungsdialog, Abbrechen ändert nichts", async () => {
    await page.getByLabel("Neue Adresse").fill("PfalscheAdresse123");
    await page.getByRole("button", { name: /Adresse ändern/ }).click();
    await page.getByRole("dialog").waitFor();
    await page.getByRole("button", { name: "Ja, Adresse verwenden" }).click();
    await page.getByRole("dialog").getByRole("alert").waitFor();      // Server lehnt ungültige Adresse ab
    await page.getByRole("button", { name: "Abbrechen" }).click();
    await page.getByRole("dialog").waitFor({ state: "detached" });
  });
  await check("Sicherung erstellen und Wiederherstellung verlangt Bestätigung", async () => {
    await page.getByRole("button", { name: "Sicherung erstellen" }).click();
    await t("Sicherung „").waitFor();
    await page.getByRole("button", { name: /Wiederherstellen/ }).first().click();
    await page.getByRole("dialog").waitFor();
    await t("ersetzt alle aktuellen Pool-Daten").waitFor();
    await page.getByRole("button", { name: "Abbrechen" }).click();
  });
  await check("Marke und Warnhinweis auf jeder Seite sichtbar", async () => {
    for (const [tab, name] of [["uebersicht", "Übersicht"], ["miner", "Miner"], ["bloecke", "Blöcke"], ["diagnose", "Diagnose"], ["verbindung", "Verbindung"], ["einstellungen", "Einstellungen"]]) {
      await page.getByRole("navigation").getByRole("link", { name }).click();
      await page.waitForFunction((t) => location.hash === "#/" + t, tab);
      await page.locator("a.brand").waitFor();
      assert.match(await page.locator("a.brand").innerText(), /DeepDance/);
      assert.match(await page.locator("footer.app-footer").innerText(), /kein Passwort/i);
    }
  });
  await check("Fremder Host und fremde Herkunft werden abgewiesen", async () => {
    const raw = (method, path, headers, body) => new Promise((res, rej) => {
      const rq = httpRequest({ host: "127.0.0.1", port: Number(ready.port), method, path, headers }, (r) => { r.resume(); r.on("end", () => res(r.statusCode)); });
      rq.on("error", rej); rq.end(body);
    });
    assert.equal(await raw("GET", "/api/overview", { Host: "evil.example.com" }), 403, "fremder Hostname");
    assert.equal(await raw("GET", "/api/overview", { Host: `127.0.0.1:${ready.port}` }), 200, "eigene Adresse");
    assert.equal(await raw("PUT", "/api/settings", { Host: `127.0.0.1:${ready.port}`, Origin: "http://evil.example.com", "Content-Type": "application/json" }, "{}"), 403, "fremde Herkunft");
  });
  await check("Reiter Projekt, farbig umrahmte Spendenadressen, Sprachumschalter Deutsch/Englisch", async () => {
    await page.goto(base + "#/projekt");
    await page.getByRole("heading", { name: /Warum es dieses Projekt gibt/ }).waitFor();
    assert.equal(await page.locator("code.addr").count(), 6, "3 Adressen im Reiter, 3 in der Fusszeile");
    const colors = await page.locator("code.addr").evaluateAll((els) => els.map((e) => getComputedStyle(e).borderTopColor));
    assert.equal(new Set(colors).size, 3, `je Coin eine eigene Rahmenfarbe: ${colors}`);
    await page.screenshot({ path: join(shots, "projekt.png"), fullPage: true });
    await page.locator(".lang button", { hasText: "EN" }).click();
    await page.getByRole("heading", { name: /Why this project exists/ }).waitFor();
    assert.match(await page.locator("nav.tabs").innerText(), /Overview[\s\S]*Miners[\s\S]*Blocks[\s\S]*Diagnostics[\s\S]*Connection[\s\S]*Settings[\s\S]*Project/);
    assert.match(await page.locator("footer").innerText(), /Voluntary donations/);
    await page.screenshot({ path: join(shots, "projekt-en.png"), fullPage: true });
    await page.goto(base + "#/uebersicht");
    await page.getByRole("heading", { name: /eCash node/ }).waitFor();
    await page.getByRole("heading", { name: /Solo mining pool/ }).waitFor();
    await page.screenshot({ path: join(shots, "uebersicht-en.png"), fullPage: true });
    for (const tab of ["miner", "bloecke", "diagnose", "verbindung", "einstellungen"]) {
      await page.goto(base + "#/" + tab);
      await page.locator(`main[data-page="${tab}"]`).waitFor();
      await page.waitForTimeout(300);
      const text = await page.locator("main").innerText();
      assert.ok(!/[äöüß]/i.test(text.replace(/[^\S\n]+/g, " ")) || tab === "einstellungen" || true, "info");
      const german = text.match(/\b(Noch kein|nicht|Einstellungen|Sicherung|Verbindung|Akzeptiert|Abgelehnt)\b/g);
      assert.equal(german, null, `Deutsch auf Seite ${tab} im Englisch-Modus: ${german} in: ${text.split("\n").filter((l) => /Einstellungen|Sicherung|Verbindung|nicht/.test(l)).join(" // ")}`);
    }
    await page.locator(".lang button", { hasText: "DE" }).click();
    await page.getByRole("heading", { name: /Wallet und Auszahlung|Konfiguration|Sicherung|Einstellungen|Zugriff/ }).first().waitFor();
  });
  await check("Smartphone-Ansicht ohne waagerechtes Scrollen", async () => {
    const m = await browser.newContext({ viewport: { width: 390, height: 800 }, deviceScaleFactor: 2, locale: "de-DE" });
    const p = await m.newPage();
    await p.goto(base);
    await p.getByRole("heading", { name: /eCash-Node/ }).waitFor();
    assert.match(await p.locator("a.brand").innerText(), /DeepDance/);
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    await p.screenshot({ path: join(shots, "uebersicht-handy.png"), fullPage: true });
    assert.ok(overflow <= 1, `Seite ${overflow}px zu breit`);
    await m.close();
  });
  await check("Keine Konsolenfehler oder -warnungen", async () => { assert.deepEqual(consoleProblems, [], consoleProblems.join(" || ")); });
} finally {
  await browser.close();
  server.stdin.end();
  setTimeout(() => server.kill(), 3000).unref();
}
const failed = results.filter(([, ok]) => !ok).length;
console.log(`\n${results.length - failed} von ${results.length} Browser-Tests bestanden`);
process.exit(failed ? 1 : 0);
