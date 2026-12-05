import { COIN } from "../lib/coin.ts";
import { CONTACT_URL, DONATIONS } from "../lib/donate.ts";
import { CopyButton, Panel } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

export function Project() {
  return (
    <>
      <Panel title={tr("Warum es dieses Projekt gibt")}>
        <p>{tr("Ich hatte es satt, überall Gebühren zu zahlen. Fast jeder Pool und jeder Solo-Dienst behält einen Teil von dem, was du erarbeitest. Deshalb gibt es dieses Projekt, und deshalb sind meine Nodes davon komplett befreit:")}
          <strong>{tr(" Der Pool behält keinen Anteil.")}</strong>{tr(" Findest du einen Block, geht die Belohnung an die Adresse, die du im Dashboard hinterlegt hast.")}</p>
        <p className="note">{tr(COIN.feeNote)}</p>
        <p className="note"><strong>{tr("SHA-256-Node")}</strong>: {tr(COIN.algoNote)}</p>
      </Panel>
      <Panel title={tr("Dein eigenes Netz, kurze Wege")}>
        <p>{tr("Das Ganze ist dafür gedacht, auf einem eigenen Raspberry Pi im Heimnetz zu laufen. Node und Miner sprechen dann direkt miteinander, ohne Umweg über fremde Server. Das spart Laufzeit und du behältst die Kontrolle über alles.")}</p>
      </Panel>
      <Panel title={tr("Immer aktuell, immer kostenlos")}>
        <p>{tr("Alle Nodes laufen mit der aktuellen Blockchain und werden immer kostenlos aktualisiert. Bei Fragen melde dich gern direkt bei mir:")} <a href={CONTACT_URL} target="_blank" rel="noopener noreferrer">github.com/DeepDance77</a>.</p>
      </Panel>
      <Panel title={tr("Freiwillig unterstützen")}>
        <p>{tr("Wenn dir das Projekt gefällt, freue ich mich über eine Spende. Sie ist freiwillig und nirgends Voraussetzung.")}</p>
        <ul className="donate-list">
          {DONATIONS.map((d) => (
            <li key={d.coin} className="donate-item" data-coin={d.coin}><strong>{d.coin}</strong> <code className="addr">{d.full}</code> <CopyButton text={d.full} label={tr("Kopieren")} /></li>
          ))}
        </ul>
      </Panel>
    </>
  );
}
