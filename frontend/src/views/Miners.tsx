// Bereich C: Miner.
import { useState } from "react";
import { useApp, useLoad } from "../store.tsx";
import { attemptRows, minerRows } from "../lib/viewmodels.ts";
import { formatNumber } from "../lib/format.ts";
import { Badge, Loading, Message, Panel, Table } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

export function Miners() {
  const { api } = useApp();
  const miners = useLoad(() => api.miners(), [api], 5000);
  const attempts = useLoad(() => api.attempts(30), [api], 15000);
  const [open, setOpen] = useState<string | null>(null);
  if (miners.error && !miners.data) return <Message tone="bad">{miners.error}</Message>;
  if (!miners.data) return <Loading what={tr("Miner")} />;
  const rows = minerRows(miners.data.miners);
  const t = miners.data.totals;
  return (
    <>
      {miners.error ? <Message tone="warn">{tr("Aktualisierung fehlgeschlagen: {error}. Angezeigt werden die letzten bekannten Werte.", { error: miners.error })}</Message> : null}
      <Panel title={tr("Miner")} actions={<span className="note">{tr("{n} online · {m} offline · Hashrate ist eine Schätzung", { n: t.miners_online, m: t.miners_offline })}</span>}>
        <Table
          head={[{ text: "Worker" }, { text: "Status" }, { text: "IP" }, { text: tr("Hashrate (5 Min)"), num: true }, { text: "Ø", num: true }, { text: "Difficulty", num: true },
            { text: tr("Akzeptiert"), num: true }, { text: tr("Abgelehnt"), num: true }, { text: tr("Letzter Share") }, { text: tr("Verbunden") }, { text: tr("Abbrüche"), num: true }, { text: "" }]}
          rows={rows.map((m) => [
            <strong key="w">{m.worker}</strong>, <Badge key="s" label={m.status} />, m.ip,
            <span key="h">{m.hashrate}{m.hashrateNote ? <div className="note">{m.hashrateNote}</div> : null}</span>,
            m.average, m.difficulty, m.accepted, <span key="r">{m.rejected}<div className="note">{m.rejectedPct}</div></span>, m.lastShare, m.connected,
            <span key="d">{m.drops}{m.dropNote ? <div className="note">{m.dropNote}</div> : null}</span>,
            <button key="b" className="link" onClick={() => setOpen(open === m.worker ? null : m.worker)} aria-expanded={open === m.worker}>Details</button>,
          ])}
          empty={tr("Noch kein Miner verbunden. Die Verbindungsdaten stehen unter „Verbindung“.")}
        />
        {rows.filter((m) => m.worker === open).map((m) => (
          <div key={m.worker} className="card" style={{ marginTop: ".75rem" }}>
            <h3>{m.worker}</h3>
            <p className="note">{tr("Gerät: {agent} · Letzter Verbindungsversuch: {attempt} · Bester Share: {best}", { agent: m.userAgent, attempt: m.lastAttempt, best: m.bestShare })}</p>
            <Table head={[{ text: tr("Fenster") }, { text: "Hashrate", num: true }, { text: "Shares", num: true }, { text: tr("Hinweis") }]}
              rows={m.windows.map((w) => [w.label, w.text, formatNumber(w.shares), <span className="note" key="n">{w.note}</span>])} empty="" />
            {m.rejectedReasons.length ? <p>{tr("Ablehnungsgründe: {list}", { list: m.rejectedReasons.map((r) => `${r.text} (${formatNumber(r.count)})`).join(", ") })}</p> : null}
          </div>
        ))}
      </Panel>
      <Panel title={tr("Letzte Verbindungsversuche")}>
        <Table head={[{ text: tr("Zeit") }, { text: "IP" }, { text: tr("Ergebnis") }, { text: tr("Einzelheiten") }]}
          rows={attemptRows(attempts.data?.attempts ?? []).map((a) => [a.time, a.ip, <Badge key="o" label={a.outcome} />, a.detail])} empty={tr("Keine Versuche aufgezeichnet.")} />
      </Panel>
    </>
  );
}
