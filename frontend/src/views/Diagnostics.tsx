// Bereich G: Mining-Diagnose. Zeigt strikt getrennt: gueltiger Pool-Share, Share auf Netzwerk-Target, Blockkandidat, Blockstatus.
import { useState } from "react";
import { useApp, useLoad } from "../store.tsx";
import { formatDifficulty, formatNumber, formatTime } from "../lib/format.ts";
import { REJECT_REASON, SHARE_STATUS, labelOf } from "../lib/labels.ts";
import type { ShareDetail } from "../lib/types.ts";
import { Badge, Cards, CopyButton, Loading, Message, Panel, Table, errorText } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

const FILTERS: Array<[string, string]> = [["", "Alle"], ["rejected", "Abgelehnt"], ["stale", "Veraltet"], ["block_candidate", "Blockkandidaten"], ["accepted", "Akzeptiert"]];

export function Diagnostics() {
  const { api } = useApp();
  const [filter, setFilter] = useState("");
  const [detail, setDetail] = useState<ShareDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const stats = useLoad(() => api.diagnosticStats(), [api], 10000);
  const shares = useLoad(() => api.shares({ limit: 50, status: filter }), [api, filter], 10000);
  const events = useLoad(() => api.events({ limit: 30 }), [api], 15000);
  const errors = useLoad(() => api.errors(30), [api], 30000);

  const show = async (id: number) => {
    setDetailError(null);
    try { setDetail(await api.share(id)); } catch (e) { setDetailError(errorText(e)); }
  };
  const st = stats.data?.stored;
  if (stats.error && !stats.data) return <Message tone="bad">{stats.error}</Message>;
  if (!st) return <Loading what={tr("Diagnose")} />;

  return (
    <>
      <Panel title={tr("Mining-Diagnose")}>
        <Cards cards={[
          { key: "checked", label: tr("Geprüfte Shares"), value: formatNumber(st.checked) },
          { key: "accepted", label: tr("Akzeptierte Shares"), value: formatNumber(st.accepted) },
          { key: "rejected", label: tr("Abgelehnte Shares"), value: formatNumber(st.rejected), tone: st.rejected ? "warn" : undefined },
          { key: "net", label: tr("Shares auf Netzwerk-Target"), value: formatNumber(st.reached_network_target), hint: tr("Erreichen das echte Blockziel") },
          { key: "cand", label: tr("Mögliche Blockfunde"), value: formatNumber(st.block_candidates) },
          { key: "sub", label: tr("Eingereichte Blöcke"), value: formatNumber(st.blocks_submitted) },
          { key: "acc", label: tr("Von der Node akzeptiert"), value: formatNumber(st.blocks_accepted), tone: st.blocks_accepted ? "ok" : undefined },
          { key: "rej", label: tr("Von der Node abgelehnt"), value: formatNumber(st.blocks_rejected), tone: st.blocks_rejected ? "bad" : undefined },
        ]} />
        <p className="note">{tr(st.note)} {tr("Ein gültiger Pool-Share ist nicht automatisch ein gültiger Block: Nur Shares, deren Hash das Netzwerk-Target erreicht, werden als Block eingereicht.")}</p>
        {Object.keys(st.rejected_by_reason).length ? (
          <p>{tr("Ablehnungsgründe: {list}", { list: Object.entries(st.rejected_by_reason).map(([r, c]) => `${labelOf(REJECT_REASON, r).text} (${formatNumber(c)})`).join(", ") })}</p>
        ) : null}
      </Panel>

      <Panel title={tr("Letzte Shares")}>
        <div className="tabs-sub" role="group" aria-label="Filter">
          {FILTERS.map(([k, label]) => <button key={k || "all"} aria-pressed={filter === k} onClick={() => setFilter(k)}>{tr(label)}</button>)}
        </div>
        {shares.error ? <Message tone="warn">{shares.error}</Message> : null}
        <Table
          head={[{ text: tr("Zeit") }, { text: "Worker" }, { text: tr("Höhe"), num: true }, { text: "Difficulty", num: true }, { text: tr("Ergebnis") }, { text: tr("Grund") }, { text: tr("Block-Target") }, { text: "" }]}
          rows={(shares.data?.shares ?? []).map((s) => [
            formatTime(s.time), s.worker ?? "—", formatNumber(s.height), formatDifficulty(s.credited_difficulty ?? s.difficulty),
            <Badge key="s" label={labelOf(SHARE_STATUS, s.status)} />, s.reason ? labelOf(REJECT_REASON, s.reason).text : "",
            s.meets_network_target ? <span key="t" className="tone-ok">{tr("erreicht")}</span> : tr("nein"),
            <button key="d" className="link" onClick={() => void show(s.id)}>{tr("Daten")}</button>,
          ])}
          empty={tr("Keine Shares in dieser Auswahl.")}
        />
        {detailError ? <Message tone="bad">{detailError}</Message> : null}
        {detail ? (
          <div className="card" style={{ marginTop: ".75rem" }}>
            <div className="row"><h3 style={{ margin: 0 }}>{tr("Share {id}", { id: detail.id })}</h3><button className="link" onClick={() => setDetail(null)}>{tr("Schließen")}</button></div>
            <table><tbody>
              {([
                ["Worker", detail.worker], ["Job", detail.job_id], [tr("Blockvorlage"), detail.template_id], ["Nonce", detail.nonce != null ? detail.nonce.toString(16).padStart(8, "0") : null],
                ["nTime", detail.ntime != null ? detail.ntime.toString(16).padStart(8, "0") : null], ["Extranonce1", detail.extranonce1], ["Extranonce2", detail.extranonce2],
                ["Version", detail.version != null ? detail.version.toString(16).padStart(8, "0") : null], [tr("Block-Header (80 Byte)"), detail.header_hex], [tr("SHA256d-Hash"), detail.hash],
                [tr("Share-Target"), detail.share_target], [tr("Netzwerk-Target"), detail.network_target],
              ] as Array<[string, string | null]>).map(([k, v]) => <tr key={k}><th>{tr(k)}</th><td><code>{v ?? "—"}</code></td></tr>)}
            </tbody></table>
            {detail.header_hex ? <CopyButton text={detail.header_hex} label={tr("Header kopieren")} /> : null}
          </div>
        ) : null}
      </Panel>

      <Panel title={tr("Ereignisse")}>
        <Table head={[{ text: tr("Zeit") }, { text: tr("Stufe") }, { text: tr("Art") }, { text: tr("Meldung") }]}
          rows={(events.data?.events ?? []).map((e) => [formatTime(e.time), e.level, e.type, e.message ?? e.data ?? ""])} empty={tr("Keine Ereignisse.")} />
      </Panel>
      <Panel title={tr("Fehlerprotokoll")}>
        <Table head={[{ text: tr("Zeit") }, { text: tr("Quelle") }, { text: tr("Meldung") }]}
          rows={(errors.data?.errors ?? []).map((e) => [formatTime(e.time), e.source, e.message])} empty={tr("Keine Fehler aufgezeichnet.")} />
      </Panel>
    </>
  );
}
