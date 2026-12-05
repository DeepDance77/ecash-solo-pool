// Bereiche A (Node), B (Pool), D (Wallet), E (Difficulty) des Dashboards.
import { useApp, useLoad } from "../store.tsx";
import { nodeView, poolView, walletView } from "../lib/viewmodels.ts";
import { formatDifficulty, formatNumber } from "../lib/format.ts";
import { DIFFICULTY_REASON, labelOf } from "../lib/labels.ts";
import { formatTime } from "../lib/format.ts";
import { Badge, Banner, Cards, Loading, Message, Panel, Table } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

export function Overview() {
  const { overview, overviewError, api } = useApp();
  const diff = useLoad(() => api.difficulty(), [api], 20000);
  if (!overview) return overviewError ? <Message tone="bad">{overviewError}</Message> : <Loading what={tr("Übersicht")} />;
  const node = nodeView(overview.node);
  const pool = poolView(overview.pool);
  const wallet = walletView(overview.payout, overview.pool.blocks.last);
  const s = diff.data?.settings ?? {};

  return (
    <>
      {overviewError ? <Message tone="warn">{tr("Aktualisierung fehlgeschlagen: {error}. Angezeigt werden die letzten bekannten Werte.", { error: overviewError })}</Message> : null}
      <Banner banner={node.banner} />
      <Banner banner={pool.banner} />
      {!overview.payout.configured ? <Message tone="warn">{tr("Es ist noch keine Auszahladresse hinterlegt. Ohne sie gibt der Pool keine Jobs aus. Trage sie unter „Einstellungen“ ein.")}</Message> : null}

      <Panel title={tr("eCash-Node")} actions={<Badge label={node.status} />}>
        <Cards cards={node.cards} />
        {node.warnings.map((w) => <p className="note" key={w}>{tr(w)}</p>)}
      </Panel>

      <Panel title={tr("Solo-Mining-Pool")} actions={<Badge label={pool.status} />}>
        <Cards cards={pool.cards} />
        <h3 style={{ marginTop: "1rem" }}>{tr("Hashrate (Schätzung aus eingereichten Shares)")}</h3>
        <Table head={[{ text: tr("Fenster") }, { text: "Hashrate", num: true }, { text: "Shares", num: true }, { text: tr("Hinweis") }]}
          rows={pool.hashrates.map((h) => [h.label, h.text, formatNumber(h.shares), <span className="note" key="n">{h.note}</span>])} empty={tr("Keine Daten.")} />
      </Panel>

      <Panel title={tr("Wallet und Auszahlung")}>
        {wallet.configured ? (
          <>
            <Cards cards={[
              { key: "addr", label: tr("Auszahladresse"), value: wallet.address, title: wallet.address },
              { key: "kind", label: tr("Adressart"), value: wallet.kindText },
              { key: "net", label: tr("Netzwerk"), value: wallet.network },
            ]} />
            <p className="note">{wallet.explanation}</p>
          </>
        ) : <Message tone="warn">{tr("Keine Auszahladresse gesetzt.")}</Message>}
        <h3>{tr("Letzter Blockfund")}</h3>
        {wallet.last ? (
          <Cards cards={[
            { key: "h", label: tr("Höhe"), value: wallet.last.height }, { key: "st", label: "Status", value: wallet.last.status.text, tone: wallet.last.status.tone },
            { key: "rw", label: tr("Belohnung"), value: wallet.last.reward }, { key: "cf", label: tr("Bestätigungen"), value: wallet.last.confirmations },
            { key: "po", label: tr("Auszahlung"), value: wallet.last.payout.text, tone: wallet.last.payout.tone, hint: wallet.last.maturity },
          ]} />
        ) : <p className="muted">{tr("Noch kein Block gefunden. Das ist beim Solo-Mining normal: Die Wahrscheinlichkeit hängt allein von deiner Hashrate im Verhältnis zum Netzwerk ab.")}</p>}
      </Panel>

      <Panel title="Difficulty">
        {diff.error ? <Message tone="warn">{diff.error}</Message> : null}
        {diff.data ? (
          <>
            <Cards cards={[
              { key: "mode", label: tr("Betriebsart"), value: s["diff_mode"] === "fixed" ? tr("Fest") : tr("Automatisch") },
              { key: "start", label: "Start", value: formatDifficulty(Number(s["start_difficulty"])) },
              { key: "min", label: "Minimum", value: formatDifficulty(Number(s["min_difficulty"])) },
              { key: "max", label: "Maximum", value: s["unlimited_max_difficulty"] === true ? tr("Keine Obergrenze") : formatDifficulty(Number(s["max_difficulty"])) },
              { key: "tgt", label: tr("Zielzeit pro Share"), value: `${s["target_share_time"] ?? "—"} s` },
              { key: "ret", label: tr("Anpassungsintervall"), value: `${s["retarget_interval"] ?? "—"} s` },
            ]} />
            <p className="note">{tr("Die Share-Difficulty ist eine Einstellung des Pools für die Miner. Sie verändert nie die Netzwerk-Difficulty und entscheidet nicht darüber, ob ein Block gefunden wird.")}</p>
            <h3>{tr("Zuletzt geändert")}</h3>
            <Table head={[{ text: tr("Zeit") }, { text: "Worker" }, { text: tr("Von"), num: true }, { text: tr("Auf"), num: true }, { text: tr("Grund") }]}
              rows={diff.data.recent_changes.slice(0, 10).map((c) => [formatTime(c.time), c.worker ?? "—", formatDifficulty(c.old), formatDifficulty(c.new), labelOf(DIFFICULTY_REASON, c.reason).text])}
              empty={tr("Noch keine Anpassungen.")} />
          </>
        ) : <Loading what="Difficulty" />}
      </Panel>
    </>
  );
}
