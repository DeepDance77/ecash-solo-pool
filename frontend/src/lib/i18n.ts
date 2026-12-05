// Sprachwahl (Deutsch/Englisch). Texte im Code sind deutsch und werden mit tr() uebersetzt; fehlt eine Uebersetzung, bleibt es deutsch.
import { EN } from "./en.ts";

export type Lang = "de" | "en";
let current: Lang = "de";

export function getLang(): Lang { return current; }

export function setLang(l: Lang): void {
  current = l;
  try { localStorage.setItem("lang", l); } catch { /* Speicher nicht verfuegbar */ }
}

/** Gespeicherte Wahl, sonst Browsersprache (deutsch -> Deutsch, alles andere -> Englisch). */
export function initialLang(): Lang {
  try { const s = localStorage.getItem("lang"); if (s === "de" || s === "en") return s; } catch { /* ignorieren */ }
  const nav = typeof navigator !== "undefined" ? navigator.language : "de";
  return nav.toLowerCase().startsWith("de") ? "de" : "en";
}

export function tr(de: string, vars?: Record<string, string | number | null | undefined>): string {
  let s = current === "en" ? (EN[de] ?? de) : de;
  if (vars) s = s.replace(/\{(\w+)\}/g, (m, k: string) => (k in vars ? String(vars[k] ?? "") : m));
  return s;
}

export const locale = (): string => (current === "en" ? "en-GB" : "de-DE");
export const decimalSep = (): string => (current === "en" ? "." : ",");
