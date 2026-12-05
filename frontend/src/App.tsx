import { useEffect, useState } from "react";
import { AppProvider, useApp } from "./store.tsx";
import { Logo } from "./Logo.tsx";
import { Overview } from "./views/Overview.tsx";
import { Miners } from "./views/Miners.tsx";
import { Blocks } from "./views/Blocks.tsx";
import { Diagnostics } from "./views/Diagnostics.tsx";
import { Connection } from "./views/Connection.tsx";
import { Settings } from "./views/Settings.tsx";
import { Project } from "./views/Project.tsx";
import { COIN } from "./lib/coin.ts";
import { DONATIONS } from "./lib/donate.ts";
import { getLang, setLang, tr, type Lang } from "./lib/i18n.ts";

const ROUTES = [
  { id: "uebersicht", label: "Übersicht", view: Overview }, { id: "miner", label: "Miner", view: Miners }, { id: "bloecke", label: "Blöcke", view: Blocks },
  { id: "diagnose", label: "Diagnose", view: Diagnostics }, { id: "verbindung", label: "Verbindung", view: Connection }, { id: "einstellungen", label: "Einstellungen", view: Settings }, { id: "projekt", label: "Projekt", view: Project },
] as const;

function currentRoute(): string {
  const h = typeof window === "undefined" ? "" : window.location.hash.replace(/^#\/?/, "");
  return ROUTES.some((r) => r.id === h) ? h : "uebersicht";
}

function Shell() {
  const { live } = useApp();
  const [route, setRoute] = useState(currentRoute());
  const [lang, setLangState] = useState<Lang>(getLang());
  const switchLang = (l: Lang) => { setLang(l); setLangState(l); document.documentElement.lang = l; };
  useEffect(() => {
    const on = () => setRoute(currentRoute());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const View = (ROUTES.find((r) => r.id === route) ?? ROUTES[0]).view;
  // Kommt der Live-Kanal nicht zustande (z. B. weil ein Vermittler wie das App-Fenster von 5tratumOS WebSockets nicht durchreicht),
  // wird nach 4 s ehrlich gemeldet, dass die Daten per Abfrage kommen (alle 10 s), statt dauernd "Verbinde ..." zu zeigen.
  const [giveUp, setGiveUp] = useState(false);
  useEffect(() => {
    if (live === "open") { setGiveUp(false); return; }
    const t = setTimeout(() => setGiveUp(true), 4000);
    return () => clearTimeout(t);
  }, [live]);
  const polling = live !== "open" && giveUp;
  const liveText = live === "open" ? "Live" : polling ? tr("Aktualisierung alle 10 s") : tr("Verbinde …");
  return (
    <>
      <header className="app-header">
        <div className="inner top">
          <div className="title">
            <span className="app-name">eCash Solo Pool</span><span className="algo-badge" title={tr(COIN.algoNote)}>{tr("SHA-256-Node")}</span>
            <span className="live" title={tr("Verbindung für Live-Daten")}><span className={`dot ${live === "open" ? "ok" : polling ? "info" : "warn"}`} />{liveText}</span>
            <span className="lang" role="group" aria-label={tr("Sprache")}>{(["de", "en"] as const).map((l) => <button key={l} type="button" aria-pressed={lang === l} onClick={() => switchLang(l)}>{l.toUpperCase()}</button>)}</span>
          </div>
          <a className="brand" href="#/uebersicht" aria-label="DeepDance eCash XEC Solo Node">
            <span className="wordmark"><b>DeepDance</b><i>eCash XEC Solo Node</i></span>
            <Logo size={54} />
          </a>
        </div>
        <div className="inner">
          <nav className="tabs" aria-label={tr("Bereiche")}>
            {ROUTES.map((r) => <a key={r.id} data-tab={r.id} href={`#/${r.id}`} aria-current={r.id === route ? "page" : undefined}>{tr(r.label)}</a>)}
          </nav>
        </div>
      </header>
      <main data-page={route}><View /></main>
      <footer className="app-footer">
        DeepDance eCash XEC Solo Node · {tr("Dieses Dashboard hat kein Passwort. Nur im eigenen Heimnetz betreiben und nie ins Internet freigeben.")}
        <div className="donate-line">{tr("Freiwillige Spenden:")} {DONATIONS.map((d) => <span key={d.coin} className="donate-item" data-coin={d.coin}><b>{d.coin}</b> <code className="addr">{d.full}</code></span>)}</div>
      </footer>
    </>
  );
}

export function App({ baseUrl = "" }: { baseUrl?: string }) {
  return <AppProvider baseUrl={baseUrl}><Shell /></AppProvider>;
}
