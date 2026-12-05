// Bereich F: Blockhistorie mit Zeitverlauf je Block.
import { useState } from "react";
import { useApp, useLoad } from "../store.tsx";
import { blockRows } from "../lib/viewmodels.ts";
import { formatNumber } from "../lib/format.ts";
import { Badge, Loading, Message, Panel, Table, errorText } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

export function Blocks() {
  const { api } = useApp();
  const res = useLoad(() => api.blocks(100, 0), [api], 15000);
  const [open, setOpen] = useState<string | null>(null);
  const [dlError, setDlError] = useState<string | null>(null);
  const download = async (hash: string) => {
    setDlError(null);
    try {
      const d = await api.blockDiagnostics(hash, true);
      const url = URL.createObjectURL(new Blob([JSON.stringify(d, null, 2)], { type: "application/json" }));
      const a = document.createElement("a"); a.href = url; a.download = `block-diagnose-${hash.slice(0, 16)}.json`; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setDlError(errorText(e)); }
  };
  if (res.error && !res.data) return <Message tone="bad">{res.error}</Message>;
  if (!res.data) return <Loading what={tr("Blöcke")} />;
  const rows = blockRows(res.data.blocks);
  return (
    <Panel title={tr("Blockhistorie")} actions={<span className="note">{tr("{n} Einträge", { n: formatNumber(res.data.total) })}</span>}>
      <p className="note">{tr("Ein Block gilt erst als gefunden, wenn die Node ihn angenommen hat. „Zur Node übermittelt“ ist noch keine Annahme. Die Belohnung ist nach 501 Bestätigungen (Mainnet) auszahlbar.")}</p>
      <Table
        head={[{ text: tr("Höhe"), num: true }, { text: "Hash" }, { text: tr("Gefunden") }, { text: "Worker" }, { text: tr("Belohnung"), num: true }, { text: tr("Auszahladresse") }, { text: tr("Einreichung") }, { text: tr("Bestätigungen"), num: true }, { text: tr("Auszahlung") }, { text: "" }]}
        rows={rows.map((b) => [
          b.height, <code key="h" title={b.hash}>{b.hashShort}</code>, b.found, b.worker, b.reward, <code key="a">{b.address}</code>, <Badge key="s" label={b.status} />,
          b.confirmations, <span key="p"><Badge label={b.payout} /><div className="note">{b.maturity}</div></span>,
          <button key="b" className="link" onClick={() => setOpen(open === b.hash ? null : b.hash)} aria-expanded={open === b.hash}>{tr("Verlauf")}</button>,
        ])}
        empty={tr("Noch kein Block gefunden.")}
      />
      {rows.filter((b) => b.hash === open).map((b) => (
        <div className="card" key={b.hash} style={{ marginTop: ".75rem" }}>
          <h3>{tr("Block {height}", { height: b.height })}</h3>
          <p><code>{b.hash}</code></p>
          {b.reason ? <Message tone="bad">{tr("Ablehnungsgrund: {reason}", { reason: b.reason })}</Message> : null}
          <button className="btn secondary" onClick={() => void download(b.hash)}>{tr("Diagnosedatei herunterladen")}</button>
          {dlError ? <Message tone="bad">{dlError}</Message> : null}
          <ul className="timeline">{b.timeline.map((t, i) => <li key={i}>{t.time} · <strong>{t.status}</strong>{t.note ? ` – ${t.note}` : ""}</li>)}</ul>
        </div>
      ))}
    </Panel>
  );
}
