// Gemeinsame Oberflaechen-Bausteine. Reine Darstellung, keine Datenlogik.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { Banner as BannerData, Card } from "./lib/viewmodels.ts";
import type { Label } from "./lib/labels.ts";
import type { Tone } from "./lib/types.ts";

/** Text mit <strong>...</strong> ohne innerHTML: nur dieses eine Tag wird erkannt. */
export function Rich({ text }: { text: string }) {
  const parts = text.split(/(<strong>.*?<\/strong>)/);
  return <>{parts.map((p, i) => (p.startsWith("<strong>") ? <strong key={i}>{p.slice(8, -9)}</strong> : <span key={i}>{p}</span>))}</>;
}

export function Badge({ label }: { label: Label }) {
  return <span className={`badge ${label.tone}`}>{label.text}</span>;
}

export function Banner({ banner }: { banner: BannerData | null }) {
  if (!banner) return null;
  return <div className={`banner ${banner.tone}`} role={banner.tone === "bad" ? "alert" : "status"}>{banner.text}</div>;
}

export function Message({ tone, children }: { tone: Tone; children: ReactNode }) {
  return <div className={`banner ${tone}`} role={tone === "bad" ? "alert" : "status"}>{children}</div>;
}

export function Cards({ cards }: { cards: Card[] }) {
  return (
    <div className="cards">
      {cards.map((c) => (
        <div className="card" key={c.key} data-key={c.key}>
          <div className="l">{c.label}</div>
          <div className={`v ${c.tone ? `tone-${c.tone}` : ""}`} title={c.title}>{c.value}</div>
          {c.hint ? <div className="h">{c.hint}</div> : null}
        </div>
      ))}
    </div>
  );
}

export function Panel({ title, actions, children, id }: { title: string; actions?: ReactNode; children: ReactNode; id?: string }) {
  return (
    <section className="panel" id={id} aria-label={title}>
      <div className="panel-head"><h2>{title}</h2>{actions}</div>
      {children}
    </section>
  );
}

export function Loading({ what }: { what?: string }) {
  return <p className="muted" role="status">{what ? `${what} ${tr("wird geladen …")}` : tr("Wird geladen …")}</p>;
}

export function Table({ head, rows, empty }: { head: Array<{ text: string; num?: boolean }>; rows: ReactNode[][]; empty: string }) {
  if (rows.length === 0) return <p className="muted">{empty}</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr>{head.map((h, i) => <th key={i} className={h.num ? "num" : ""}>{h.text}</th>)}</tr></thead>
        <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j} className={head[j]?.num ? "num" : ""}>{c}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

/** Kopieren in die Zwischenablage; faellt auf die Auswahl zurueck, wenn der Browser es nicht erlaubt. */
export function CopyButton({ text, label = tr("Kopieren") }: { text: string; label?: string }) {
  const [state, setState] = useState<"idle" | "done" | "failed">("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setState("done");
    } catch {
      setState("failed");
    }
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => setState("idle"), 2500);
  };
  return (
    <button type="button" className="btn secondary" onClick={copy}>
      {state === "done" ? tr("Kopiert") : state === "failed" ? tr("Bitte von Hand markieren") : label}
    </button>
  );
}

export function CopyBlock({ text, label }: { text: string; label: string }) {
  return (
    <div>
      <pre className="copy" aria-label={label}>{text}</pre>
      <CopyButton text={text} />
    </div>
  );
}

export function Confirm({ title, children, confirmText, danger, busy, onConfirm, onCancel }: {
  title: string; children: ReactNode; confirmText: string; danger?: boolean; busy?: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="dialog-back" onClick={onCancel}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title} onClick={(e: { stopPropagation(): void }) => e.stopPropagation()}>
        <h2>{title}</h2>
        {children}
        <div className="row">
          <button type="button" className="btn secondary" onClick={onCancel} disabled={busy}>{tr("Abbrechen")}</button>
          <button type="button" className={`btn ${danger ? "danger" : ""}`} onClick={onConfirm} disabled={busy}>{busy ? tr("Bitte warten …") : confirmText}</button>
        </div>
      </div>
    </div>
  );
}

export function Field({ id, label, help, error, children, check }: { id: string; label: string; help?: string; error?: string; children: ReactNode; check?: boolean }) {
  return (
    <div className={`field ${check ? "check" : ""}`}>
      {check ? <label htmlFor={id}>{children}{label}</label> : <><label htmlFor={id}>{label}</label>{children}</>}
      {help ? <div className="help">{help}</div> : null}
      {error ? <div className="err" role="alert">{error}</div> : null}
    </div>
  );
}

import { ApiRequestError } from "./lib/api.ts";
import { describeError } from "./lib/labels.ts";
import { tr } from "./lib/i18n.ts";
/** Fehlertext fuer Anwender: bekannte Codes uebersetzt, Feldfehler angehaengt. */
export function errorText(e: unknown): string {
  if (e instanceof ApiRequestError) {
    const base = describeError(e.code, e.message);
    const d = e.details ? Object.entries(e.details).map(([k, v]) => `${k}: ${v}`).join("; ") : "";
    return d ? `${base} (${d})` : base;
  }
  return tr("Unerwarteter Fehler");
}
