// Formatierer fuer die Anzeige (Zahlen und Zeit je nach gewaehlter Sprache). Reine Funktionen ohne Seiteneffekte.
import { decimalSep, getLang, locale, tr } from "./i18n.ts";
export const DASH = "—";
const nf = (min: number, max: number) => new Intl.NumberFormat(locale(), { minimumFractionDigits: min, maximumFractionDigits: max });
const num = (v: number, min = 0, max = 0) => nf(min, max).format(v);
const isNum = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);

/** Drei gueltige Stellen: 123 / 12,3 / 1,23 */
function sig3(v: number): string {
  const a = Math.abs(v);
  return a >= 100 ? num(v, 0, 0) : a >= 10 ? num(v, 1, 1) : num(v, 2, 2);
}

export function formatHashrate(h: number | null | undefined): string {
  if (!isNum(h) || h < 0) return DASH;
  if (h === 0) return "0 H/s";
  const units = ["H/s", "kH/s", "MH/s", "GH/s", "TH/s", "PH/s", "EH/s"];
  let i = 0;
  let v = h;
  while (v >= 1000 && i < units.length - 1) { v /= 1000; i++; }
  if (v >= 999.5 && i < units.length - 1) { v /= 1000; i++; }
  return `${sig3(v)} ${units[i]}`;
}

export function formatDifficulty(d: number | null | undefined): string {
  if (!isNum(d) || d < 0) return DASH;
  if (d === 0) return "0";
  const dec = decimalSep();
  if (d < 0.001) return d.toExponential(1).replace(".", dec).replace("e-", "e-").replace("e+", "e");
  if (d < 1000) {
    const esc = dec === "." ? "\\." : dec;
    return num(d, 0, d < 1 ? 4 : d < 10 ? 2 : 0).replace(new RegExp(`(${esc}\\d*?)0+$`), "$1").replace(new RegExp(`${esc}$`), "");
  }
  const suffix = ["k", "M", "G", "T", "P"];
  let i = -1;
  let v = d;
  while (v >= 1000 && i < suffix.length - 1) { v /= 1000; i++; }
  return `${sig3(v)} ${suffix[i]}`;
}

export function formatNumber(n: number | null | undefined): string {
  return isNum(n) ? num(Math.round(n)) : DASH;
}

export function formatPercent(v: number | null | undefined, digits = 2): string {
  return isNum(v) ? `${num(v, digits, digits)} %` : DASH;
}

export function formatDuration(seconds: number | null | undefined): string {
  if (!isNum(seconds) || seconds < 0) return DASH;
  const s = Math.floor(seconds);
  if (s < 60) return `${s} s`;
  const [uMin, uH, uD] = getLang() === "en" ? ["min", "h", "d"] : ["Min", "Std", "T"];
  if (s < 3600) { const m = Math.floor(s / 60), r = s % 60; return r ? `${m} ${uMin} ${r} s` : `${m} ${uMin}`; }
  if (s < 86400) { const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60); return m ? `${h} ${uH} ${m} ${uMin}` : `${h} ${uH}`; }
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
  return h ? `${d} ${uD} ${h} ${uH}` : `${d} ${uD}`;
}

export function formatAgo(seconds: number | null | undefined, never = tr("nie")): string {
  if (!isNum(seconds)) return never;
  if (seconds < 5) return tr("gerade eben");
  return tr("vor {duration}", { duration: formatDuration(seconds) });
}

/** Satoshi (1 XEC = 100) exakt in XEC, ohne Fliesskomma-Rundung. */
export function formatXec(units: number | null | undefined): string {
  if (!isNum(units) || !Number.isInteger(units)) return DASH;
  const neg = units < 0;
  const u = Math.abs(units);
  const whole = Math.floor(u / 100);
  const frac = String(u % 100).padStart(2, "0").replace(/0+$/, "");
  return `${neg ? "-" : ""}${num(whole)}${frac ? decimalSep() + frac : ""} XEC`;
}

export function formatBytes(n: number | null | undefined): string {
  if (!isNum(n) || n < 0) return DASH;
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
  return i === 0 ? `${num(v)} B` : `${sig3(v)} ${units[i]}`;
}

export function formatTime(epochSeconds: number | null | undefined, timeZone?: string): string {
  if (!isNum(epochSeconds) || epochSeconds <= 0) return DASH;
  const opts: Intl.DateTimeFormatOptions = { dateStyle: "medium", timeStyle: "medium", ...(timeZone ? { timeZone } : {}) };
  return new Intl.DateTimeFormat(locale(), opts).format(new Date(epochSeconds * 1000));
}

export function shortHash(h: string | null | undefined, head = 8, tail = 6): string {
  if (!h) return DASH;
  return h.length <= head + tail + 1 ? h : `${h.slice(0, head)}…${h.slice(-tail)}`;
}

export function relErrorLabel(rel: number | null | undefined): string {
  return isNum(rel) ? `±${Math.round(rel * 100)} %` : "";
}
