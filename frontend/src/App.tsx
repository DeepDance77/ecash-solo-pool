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
import { DONATIONS } from "./lib/donate.ts";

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
  const liveText = live === "open" ? "Live" : polling ? "Aktualisierung alle 10 s" : "Verbinde …";
  return (
    <>
      <header className="app-header">
        <div className="inner top">
          <div className="title">
            <span className="app-name">eCash Solo Pool</span>
            <span className="live" title="Verbindung für Live-Daten"><span className={`dot ${live === "open" ? "ok" : polling ? "info" : "warn"}`} />{liveText}</span>
          </div>
          <a className="brand" href="#/uebersicht" aria-label="DeepDance eCash XEC Solo Node">
            <span className="wordmark"><b>DeepDance</b><i>eCash XEC Solo Node</i></span>
            <Logo size={54} />
          </a>
        </div>
        <div className="inner">
          <nav className="tabs" aria-label="Bereiche">
            {ROUTES.map((r) => <a key={r.id} data-tab={r.id} href={`#/${r.id}`} aria-current={r.id === route ? "page" : undefined}>{r.label}</a>)}
          </nav>
        </div>
      </header>
      <main data-page={route}><View /></main>
      <footer className="app-footer">
        DeepDance eCash XEC Solo Node · Dieses Dashboard hat kein Passwort. Nur im eigenen Heimnetz betreiben und nie ins Internet freigeben.
        <div className="donate-line">Freiwillige Spenden: {DONATIONS.map((d, i) => <span key={d.coin}>{i ? " · " : ""}{d.coin} <code>{d.full}</code></span>)}</div>
      </footer>
    </>
  );
}

export function App({ baseUrl = "" }: { baseUrl?: string }) {
  return <AppProvider baseUrl={baseUrl}><Shell /></AppProvider>;
}
