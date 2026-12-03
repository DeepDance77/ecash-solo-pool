// Bereiche A (Node), B (Pool), D (Wallet), E (Difficulty) des Dashboards.
import { useApp, useLoad } from "../store.tsx";
import { nodeView, poolView, walletView } from "../lib/viewmodels.ts";
import { formatDifficulty, formatNumber } from "../lib/format.ts";
import { DIFFICULTY_REASON, labelOf } from "../lib/labels.ts";
import { formatTime } from "../lib/format.ts";
import { Badge, Banner, Cards, Loading, Message, Panel, Table } from "../ui.tsx";

export function Overview() {
  const { overview, overviewError, api } = useApp();
  const diff = useLoad(() => api.difficulty(), [api], 20000);
  if (!overview) return overviewError ? <Message tone="bad">{overviewError}</Message> : <Loading what="Übersicht" />;
  const node = nodeView(overview.node);
  const pool = poolView(overview.pool);
  const wallet = walletView(overview.payout, overview.pool.blocks.last);
  const s = diff.data?.settings ?? {};

  return (
    <>
      {overviewError ? <Message tone="warn">Aktualisierung fehlgeschlagen: {overviewError}. Angezeigt werden die letzten bekannten Werte.</Message> : null}
      <Banner banner={node.banner} />
      <Banner banner={pool.banner} />
      {!overview.payout.configured ? <Message tone="warn">Es ist noch keine Auszahladresse hinterlegt. Ohne sie gibt der Pool keine Jobs aus. Trage sie unter „Einstellungen“ ein.</Message> : null}

      <Panel title="eCash-Node" actions={<Badge label={node.status} />}>
        <Cards cards={node.cards} />
        {node.warnings.map((w) => <p className="note" key={w}>{w}</p>)}
      </Panel>

      <Panel title="Solo-Mining-Pool" actions={<Badge label={pool.status} />}>
        <Cards cards={pool.cards} />
        <h3 style={{ marginTop: "1rem" }}>Hashrate (Schätzung aus eingereichten Shares)</h3>
        <Table head={[{ text: "Fenster" }, { text: "Hashrate", num: true }, { text: "Shares", num: true }, { text: "Hinweis" }]}
          rows={pool.hashrates.map((h) => [h.label, h.text, formatNumber(h.shares), <span className="note" key="n">{h.note}</span>])} empty="Keine Daten." />
      </Panel>

      <Panel title="Wallet und Auszahlung">
        {wallet.configured ? (
          <>
            <Cards cards={[
              { key: "addr", label: "Auszahladresse", value: wallet.address, title: wallet.address },
              { key: "kind", label: "Adressart", value: wallet.kindText },
              { key: "net", label: "Netzwerk", value: wallet.network },
            ]} />
            <p className="note">{wallet.explanation}</p>
          </>
        ) : <Message tone="warn">Keine Auszahladresse gesetzt.</Message>}
        <h3>Letzter Blockfund</h3>
        {wallet.last ? (
          <Cards cards={[
            { key: "h", label: "Höhe", value: wallet.last.height }, { key: "st", label: "Status", value: wallet.last.status.text, tone: wallet.last.status.tone },
            { key: "rw", label: "Belohnung", value: wallet.last.reward }, { key: "cf", label: "Bestätigungen", value: wallet.last.confirmations },
            { key: "po", label: "Auszahlung", value: wallet.last.payout.text, tone: wallet.last.payout.tone, hint: wallet.last.maturity },
          ]} />
        ) : <p className="muted">Noch kein Block gefunden. Das ist beim Solo-Mining normal: Die Wahrscheinlichkeit hängt allein von deiner Hashrate im Verhältnis zum Netzwerk ab.</p>}
      </Panel>

      <Panel title="Difficulty">
        {diff.error ? <Message tone="warn">{diff.error}</Message> : null}
        {diff.data ? (
          <>
            <Cards cards={[
              { key: "mode", label: "Betriebsart", value: s["diff_mode"] === "fixed" ? "Fest" : "Automatisch" },
              { key: "start", label: "Start", value: formatDifficulty(Number(s["start_difficulty"])) },
              { key: "min", label: "Minimum", value: formatDifficulty(Number(s["min_difficulty"])) },
              { key: "max", label: "Maximum", value: s["unlimited_max_difficulty"] === true ? "Keine Obergrenze" : formatDifficulty(Number(s["max_difficulty"])) },
              { key: "tgt", label: "Zielzeit pro Share", value: `${s["target_share_time"] ?? "—"} s` },
              { key: "ret", label: "Anpassungsintervall", value: `${s["retarget_interval"] ?? "—"} s` },
            ]} />
            <p className="note">Die Share-Difficulty ist eine Einstellung des Pools für die Miner. Sie verändert nie die Netzwerk-Difficulty und entscheidet nicht darüber, ob ein Block gefunden wird.</p>
            <h3>Zuletzt geändert</h3>
            <Table head={[{ text: "Zeit" }, { text: "Worker" }, { text: "Von", num: true }, { text: "Auf", num: true }, { text: "Grund" }]}
              rows={diff.data.recent_changes.slice(0, 10).map((c) => [formatTime(c.time), c.worker ?? "—", formatDifficulty(c.old), formatDifficulty(c.new), labelOf(DIFFICULTY_REASON, c.reason).text])}
              empty="Noch keine Anpassungen." />
          </>
        ) : <Loading what="Difficulty" />}
      </Panel>
    </>
  );
}
