// Verbindungsdaten fuer Miner, mit kopierfertiger Konfiguration und Erklaerung zur Portfreigabe.
import { COIN } from "../lib/coin.ts";
import { useApp, useLoad } from "../store.tsx";
import { Cards, CopyBlock, Loading, Message, Panel, Table } from "../ui.tsx";

export function Connection() {
  const { api } = useApp();
  const c = useLoad(() => api.connection(), [api], 30000);
  if (c.error && !c.data) return <Message tone="bad">{c.error}</Message>;
  if (!c.data) return <Loading what="Verbindungsdaten" />;
  const d = c.data;
  return (
    <>
      {!d.payout_configured ? <Message tone="warn">Noch keine Auszahladresse: Der Benutzername unten enthält einen Platzhalter.</Message> : null}
      <Panel title="Miner einrichten">
        <Cards cards={[
          { key: "url", label: "Stratum-URL", value: d.stratum_url }, { key: "host", label: "Pool-IP / Hostname", value: d.recommended_host ?? "nicht erkannt" },
          { key: "port", label: "Port", value: String(d.stratum_port) }, { key: "user", label: "Benutzername", value: d.username, hint: "Adresse.Workername, den Workernamen frei wählen" },
          { key: "pw", label: "Passwort", value: d.password, hint: "beliebig" },
        ]} />
        <p className="note">{COIN.minerUserHelp}</p>
        <h3 style={{ marginTop: "1rem" }}>Kopierfertig</h3>
        <CopyBlock text={d.miner_config.text} label="Miner-Konfiguration" />
      </Panel>
      <Panel title="Adressen dieses Systems">
        <Table head={[{ text: "Adresse" }, { text: "Bereich" }, { text: "Quelle / Hinweis" }]}
          rows={[...d.interfaces.map((i) => [<code key="a">{i.ip}</code>, i.scope, i.ifname]), ...(d.public_ip ? [[<code key="p">{d.public_ip}</code>, "öffentlich (WAN)", d.public_ip_note ?? ""]] : [])]}
          empty="Keine Netzwerkadressen erkannt." />
        <p className="note">{d.public_ip ? "" : d.public_ip_note ?? "Öffentliche IP nicht ermittelt."}</p>
      </Panel>
      <Panel title="Wann ist eine Portfreigabe nötig?">
        <p>{d.router_hint}</p>
        <ul>
          <li>Miner im <strong>gleichen Heimnetz</strong>: keine Freigabe nötig, die LAN-IP verwenden.</li>
          <li>Miner <strong>außerhalb</strong> (anderer Standort): im Router den Stratum-Port {d.stratum_port} (TCP) auf dieses System weiterleiten und die öffentliche IP oder einen DynDNS-Namen eintragen.</li>
          <li>Das Dashboard und den Node-RPC-Port <strong>nie</strong> freigeben.</li>
        </ul>
      </Panel>
    </>
  );
}
