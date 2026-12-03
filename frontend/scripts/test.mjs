// Testlaeufer: buendelt alle tests/*.test.ts(x) mit esbuild (JSX/TypeScript) und fuehrt sie mit dem eingebauten Node-Testlaeufer aus.
import { build } from "esbuild";
import { spawnSync } from "node:child_process";
import { mkdirSync, readdirSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const out = join(root, ".test-build");
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
const only = process.argv.slice(2);
const entries = readdirSync(join(root, "tests")).filter((f) => /\.test\.tsx?$/.test(f) && (only.length === 0 || only.some((o) => f.includes(o))));
if (entries.length === 0) { console.log("keine Tests gefunden"); process.exit(0); }
await build({
  entryPoints: entries.map((f) => join(root, "tests", f)), outdir: out, bundle: true, format: "esm", platform: "node",
  target: "node22", jsx: "automatic", outExtension: { ".js": ".mjs" }, logLevel: "warning",
  banner: { js: "import { createRequire as __cr } from 'node:module'; const require = __cr(import.meta.url);" },
  define: { "process.env.NODE_ENV": '"test"' },
});
const files = entries.map((f) => join(out, f.replace(/\.tsx?$/, ".mjs")));
const r = spawnSync(process.execPath, ["--test", ...files], { stdio: "inherit", env: { ...process.env, NODE_NO_WARNINGS: "1" } });
process.exit(r.status ?? 1);
