// Baut das Dashboard mit esbuild (Vite ist in der Entwicklungsumgebung nicht verfuegbar, esbuild ist dessen Kern).
// Ergebnis: dist/index.html, dist/assets/app.<hash>.js, dist/assets/app.<hash>.css. Kein Inline-Skript (CSP-tauglich).
import { build, context } from "esbuild";
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const dist = join(root, "dist");
const watch = process.argv.includes("--watch");

const options = {
  entryPoints: { app: join(root, "src/main.tsx") },
  outdir: join(dist, "assets"),
  entryNames: "[name].[hash]",
  bundle: true,
  format: "esm",
  target: ["es2022"],
  jsx: "automatic",
  minify: !watch,
  sourcemap: watch ? "inline" : false,
  metafile: true,
  legalComments: "none",
  define: { "process.env.NODE_ENV": JSON.stringify(watch ? "development" : "production") },
  logLevel: "warning",
};

function writeIndex(meta) {
  const files = Object.keys(meta.outputs).map((f) => f.split("/").pop());
  const js = files.find((f) => f.endsWith(".js"));
  const css = files.find((f) => f.endsWith(".css"));
  let html = readFileSync(join(root, "index.html"), "utf8");
  html = html.replace("</head>", `${css ? `  <link rel="stylesheet" href="/assets/${css}">\n` : ""}</head>`);
  html = html.replace("</body>", `  <script type="module" src="/assets/${js}"></script>\n</body>`);
  writeFileSync(join(dist, "index.html"), html);
  return { js, css };
}

rmSync(dist, { recursive: true, force: true });
mkdirSync(join(dist, "assets"), { recursive: true });
try { cpSync(join(root, "public"), dist, { recursive: true }); } catch { /* kein public-Ordner */ }

if (watch) {
  const ctx = await context({ ...options, plugins: [{ name: "index", setup(b) { b.onEnd((r) => r.metafile && writeIndex(r.metafile)); } }] });
  await ctx.watch();
  console.log("beobachte Aenderungen ... (Strg+C beendet)");
} else {
  const result = await build(options);
  const { js, css } = writeIndex(result.metafile);
  const size = readdirSync(join(dist, "assets")).map((f) => `${f} ${(readFileSync(join(dist, "assets", f)).length / 1024).toFixed(1)} KiB`);
  console.log("gebaut:", { js, css }, size.join(", "));
}
