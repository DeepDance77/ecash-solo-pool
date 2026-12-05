// Verbindungsdaten fuer Miner, mit kopierfertiger Konfiguration und Erklaerung zur Portfreigabe.
import { COIN } from "../lib/coin.ts";
import { useApp, useLoad } from "../store.tsx";
import { Cards, CopyBlock, Loading, Message, Panel, Rich, Table } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

export function Connection() {
  const { api } = useApp();
  const c = useLoad(() => api.connection(), [api], 30000);
  if (c.error && !c.data) return <Message tone="bad">{c.error}</Message>;
  if (!c.data) return <Loading what={tr("Verbindungsdaten")} />;
  const d = c.data;
  return (
    <>
      {!d.payout_configured ? <Message tone="warn">{tr("Noch keine Auszahladresse: Der Benutzername unten enthält einen Platzhalter.")}</Message> : null}
      <Panel title={tr("Miner einrichten")}>
        <Cards cards={[
          { key: "url", label: tr("Stratum-URL"), value: d.stratum_url }, { key: "host", label: tr("Pool-IP / Hostname"), value: d.recommended_host ?? tr("nicht erkannt") },
          { key: "port", label: "Port", value: String(d.stratum_port) }, { key: "user", label: tr("Benutzername"), value: d.username, hint: tr("Adresse.Workername, den Workernamen frei wählen") },
          { key: "pw", label: tr("Passwort"), value: d.password, hint: tr("beliebig") },
        ]} />
        <p className="note">{tr(COIN.minerUserHelp)}</p>
        <h3 style={{ marginTop: "1rem" }}>{tr("Kopierfertig")}</h3>
        <CopyBlock text={d.miner_config.text} label={tr("Miner-Konfiguration")} />
      </Panel>
      <Panel title={tr("Adressen dieses Systems")}>
        <Table head={[{ text: tr("Adresse") }, { text: tr("Bereich") }, { text: tr("Quelle / Hinweis") }]}
          rows={[...d.interfaces.map((i) => [<code key="a">{i.ip}</code>, i.scope, i.ifname]), ...(d.public_ip ? [[<code key="p">{d.public_ip}</code>, tr("öffentlich (WAN)"), tr(d.public_ip_note ?? "")]] : [])]}
          empty={tr("Keine Netzwerkadressen erkannt.")} />
        <p className="note">{d.public_ip ? "" : d.public_ip_note ? tr(d.public_ip_note) : tr("Öffentliche IP nicht ermittelt.")}</p>
      </Panel>
      <Panel title={tr("Wann ist eine Portfreigabe nötig?")}>
        <p>{tr(d.router_hint)}</p>
        <ul>
          <li><Rich text={tr("Miner im <strong>gleichen Heimnetz</strong>: keine Freigabe nötig, die LAN-IP verwenden.")} /></li>
          <li><Rich text={tr("Miner <strong>außerhalb</strong> (anderer Standort): im Router den Stratum-Port {port} (TCP) auf dieses System weiterleiten und die öffentliche IP oder einen DynDNS-Namen eintragen.", { port: d.stratum_port })} /></li>
          <li><Rich text={tr("Das Dashboard und den Node-RPC-Port <strong>nie</strong> freigeben.")} /></li>
        </ul>
      </Panel>
    </>
  );
}
