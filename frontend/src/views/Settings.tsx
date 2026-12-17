// Einstellungen: Auszahladresse (mit Bestaetigung), allgemeine Einstellungen, Passwort, Sicherung und Wiederherstellung, Konfigurations-Export/-Import.
import { useEffect, useState, type FormEvent } from "react";
import { useApp, useLoad } from "../store.tsx";
import { CHOICE_LABELS, FIELD_META, GROUPS, buildPatch, restartKeysIn, toDraft, validateDraft, type Draft } from "../lib/settingsmeta.ts";
import type { SchemaEntry, SettingsResponse } from "../lib/types.ts";
import { formatBytes, formatTime } from "../lib/format.ts";
import { walletView } from "../lib/viewmodels.ts";
import { COIN } from "../lib/coin.ts";
import { Confirm, Field, Loading, Message, Panel, Rich, Table, errorText } from "../ui.tsx";
import { tr } from "../lib/i18n.ts";

type Note = { tone: "ok" | "bad" | "warn"; text: string } | null;
const onVal = (set: (v: string) => void) => (e: { target: { value: string } }) => set(e.target.value);

// ------------------------------------------------------------------ Auszahladresse
function PayoutSection({ data, reload }: { data: SettingsResponse; reload: () => void }) {
  const { api, refreshOverview } = useApp();
  const w = walletView(data.payout, null);
  const [address, setAddress] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<Note>(null);
  const trimmed = address.trim();

  const apply = async () => {
    setBusy(true); setError(null);
    try {
      await api.setPayout(trimmed, true);
      setConfirming(false); setAddress(""); setNote({ tone: "ok", text: tr("Die Auszahladresse wurde gespeichert und gilt ab dem nächsten Job.") });
      reload(); void refreshOverview();
    } catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };

  return (
    <Panel title={tr("Auszahladresse")}>
      {w.configured ? <p>{tr("Aktiv:")} <code>{w.address}</code> <span className="note">({w.kindText}, {w.network})</span></p> : <Message tone="warn">{tr("Noch keine Adresse gesetzt.")}</Message>}
      <p className="note">{tr("Die Belohnung eines gefundenen Blocks geht direkt an diese Adresse. Gib hier nur eine Adresse deiner eigenen Wallet ein, niemals einen privaten Schlüssel.")}</p>
      <p className="note">{tr(COIN.payoutHelp)}</p>
      {note ? <Message tone={note.tone}>{note.text}</Message> : null}
      <form onSubmit={(e: FormEvent) => { e.preventDefault(); setError(null); setConfirming(true); }}>
        <Field id="payout" label={w.configured ? tr("Neue Adresse") : tr("eCash-Adresse")}>
          <input id="payout" type="text" autoComplete="off" spellCheck={false} placeholder={COIN.addressExample} value={address} onChange={onVal(setAddress)} />
        </Field>
        <button className="btn" type="submit" disabled={!trimmed}>{w.configured ? tr("Adresse ändern …") : tr("Adresse speichern …")}</button>
      </form>
      {confirming ? (
        <Confirm title={tr("Auszahladresse bestätigen")} confirmText={tr("Ja, Adresse verwenden")} busy={busy} onConfirm={() => void apply()} onCancel={() => { setConfirming(false); setError(null); }}>
          {w.configured ? <p>{tr("Alte Adresse:")}<br /><code>{w.address}</code></p> : null}
          <p>{w.configured ? tr("Neue Adresse:") : tr("Adresse:")}<br /><code>{trimmed}</code></p>
          <p>{tr("Künftige Blöcke zahlen an diese Adresse. Kontrolliere sie Zeichen für Zeichen: Eine falsche Adresse kann nicht rückgängig gemacht werden.")}</p>
          {error ? <Message tone="bad">{error}</Message> : null}
        </Confirm>
      ) : null}
    </Panel>
  );
}

// ------------------------------------------------------------------ Allgemeine Einstellungen
function Control({ k, sc, draft, setDraft, error }: { k: string; sc: SchemaEntry; draft: Draft; setDraft: (d: Draft) => void; error?: string }) {
  const meta0 = FIELD_META[k] ?? { label: k };
  const meta = { ...meta0, label: tr(meta0.label), help: meta0.help ? tr(meta0.help) : undefined, unit: meta0.unit ? tr(meta0.unit) : meta0.unit };
  const set = (v: string | boolean) => setDraft({ ...draft, [k]: v });
  const unit = meta.unit ? ` (${meta.unit})` : "";
  const id = `s-${k}`;
  if (sc.type === "boolean") {
    return <Field id={id} label={meta.label} help={meta.help} error={error} check><input id={id} type="checkbox" checked={draft[k] === true} onChange={(e: { target: { checked: boolean } }) => set(e.target.checked)} /></Field>;
  }
  if (sc.type === "choice") {
    return (
      <Field id={id} label={meta.label} help={meta.help} error={error}>
        <select id={id} value={String(draft[k] ?? "")} onChange={onVal(set)}>{sc.options.map((o) => <option key={o} value={o}>{tr(CHOICE_LABELS[k]?.[o] ?? o)}</option>)}</select>
      </Field>
    );
  }
  return (
    <Field id={id} label={`${meta.label}${unit}`} help={meta.help} error={error}>
      <input id={id} type="text" inputMode={sc.type === "integer" || sc.type === "number" ? "decimal" : "text"} autoComplete="off" value={String(draft[k] ?? "")} onChange={onVal(set)} />
    </Field>
  );
}

function SettingsForm({ data, reload }: { data: SettingsResponse; reload: () => void }) {
  const { api, refreshOverview } = useApp();
  const [draft, setDraft] = useState<Draft>(() => toDraft(data.settings, data.schema));
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note>(null);
  const [showAdvanced, setShowAdvanced] = useState(false);
  useEffect(() => { if (!dirty) setDraft(toDraft(data.settings, data.schema)); }, [data, dirty]);

  const errors = validateDraft(draft, data.schema);
  const patch = buildPatch(data.settings, draft, data.schema);
  const changed = Object.keys(patch).length;
  const update = (d: Draft) => { setDirty(true); setDraft(d); setNote(null); };

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (Object.keys(errors).length || !changed) return;
    setBusy(true);
    try {
      const r = await api.updateSettings(patch);
      const restart = r.restart_required.length ? " " + tr("Ein Neustart ist nötig für: {list}.", { list: r.restart_required.map((k) => tr(FIELD_META[k]?.label ?? k)).join(", ") }) : "";
      setNote({ tone: r.restart_required.length ? "warn" : "ok", text: tr(r.changed.length === 1 ? "Gespeichert ({n} Änderung)." : "Gespeichert ({n} Änderungen).", { n: r.changed.length }) + restart });
      setDirty(false); reload(); void refreshOverview();
    } catch (err) { setNote({ tone: "bad", text: errorText(err) }); }
    finally { setBusy(false); }
  };

  const restartNeeded = restartKeysIn(patch, data.schema);
  return (
    <form onSubmit={save} aria-label={tr("Einstellungen")}>
      <Panel title={tr("Laufende Version")}>
        <p><strong>{data.version ?? "?"}</strong></p>
        <p className="note">{tr("Das ist die Version, die gerade im Container läuft. Nach einem Update hier prüfen, ob die neue Version wirklich aktiv ist.")}</p>
      </Panel>
      <label className="note"><input type="checkbox" checked={showAdvanced} onChange={(e: { target: { checked: boolean } }) => setShowAdvanced(e.target.checked)} /> {tr("Erweiterte Einstellungen anzeigen")}</label>
      {GROUPS.map((g) => (
        <Panel key={g.id} title={tr(g.title)} id={`grp-${g.id}`}>
          {g.description ? <p className="note">{tr(g.description)}</p> : null}
          <div className="grid2">
            {g.keys.filter((k) => data.schema[k] && (showAdvanced || !FIELD_META[k]?.advanced)).map((k) => (
              <Control key={k} k={k} sc={data.schema[k] as SchemaEntry} draft={draft} setDraft={update} error={errors[k]} />
            ))}
          </div>
        </Panel>
      ))}
      {restartNeeded.length ? <Message tone="info">{tr("Diese Änderungen greifen erst nach einem Neustart: {list}.", { list: restartNeeded.map((k) => tr(FIELD_META[k]?.label ?? k)).join(", ") })}</Message> : null}
      {note ? <Message tone={note.tone}>{note.text}</Message> : null}
      <div className="row">
        <button className="btn" type="submit" disabled={busy || !changed || Object.keys(errors).length > 0}>{busy ? tr("Speichere …") : changed ? tr("Speichern ({n})", { n: changed }) : tr("Speichern")}</button>
        <button className="btn secondary" type="button" disabled={!dirty} onClick={() => { setDraft(toDraft(data.settings, data.schema)); setDirty(false); setNote(null); }}>{tr("Zurücksetzen")}</button>
        {Object.keys(errors).length ? <span className="note tone-bad">{tr("Bitte die markierten Felder korrigieren.")}</span> : null}
      </div>
    </form>
  );
}

// ------------------------------------------------------------------ Sicherung
function BackupSection({ reload }: { reload: () => void }) {
  const { api, refreshOverview } = useApp();
  const list = useLoad(() => api.backups(), [api], 0);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<Note>(null);
  const [error, setError] = useState<string | null>(null);

  const create = async () => {
    setBusy(true);
    try { const r = await api.createBackup(); setNote({ tone: "ok", text: tr("Sicherung „{name}“ erstellt ({size}).", { name: r.name, size: formatBytes(r.size) }) }); list.reload(); }
    catch (e) { setNote({ tone: "bad", text: errorText(e) }); }
    finally { setBusy(false); }
  };
  const restore = async () => {
    if (!restoring) return;
    setBusy(true); setError(null);
    try { await api.restoreBackup(restoring); setRestoring(null); setNote({ tone: "ok", text: tr("Wiederhergestellt.") }); list.reload(); reload(); void refreshOverview(); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  };
  const exportConfig = async () => {
    try {
      const cfg = await api.exportConfig();
      const url = URL.createObjectURL(new Blob([JSON.stringify(cfg, null, 2)], { type: "application/json" }));
      const a = document.createElement("a"); a.href = url; a.download = "ecash-solo-pool-konfiguration.json"; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setNote({ tone: "bad", text: errorText(e) }); }
  };
  const importConfig = async (file: File | undefined) => {
    if (!file) return;
    try {
      const cfg = JSON.parse(await file.text()) as Record<string, unknown>;
      const r = await api.importConfig(cfg, false);
      setNote({ tone: r.restart_required.length ? "warn" : "ok", text: tr("Importiert: {n} Einstellungen geändert.{restart}", { n: r.changed.length, restart: r.restart_required.length ? tr(" Neustart nötig für einige.") : "" }) });
      reload();
    } catch (e) { setNote({ tone: "bad", text: e instanceof SyntaxError ? tr("Die Datei ist kein gültiges JSON.") : errorText(e) }); }
  };

  return (
    <Panel title={tr("Sicherung und Wiederherstellung")} actions={<button className="btn" onClick={() => void create()} disabled={busy}>{tr("Sicherung erstellen")}</button>}>
      <p className="note">{tr("Gesichert wird die Datenbank des Pools (Einstellungen, Blockhistorie, Statistik). Die Blockchain gehört der Node und ist nicht enthalten. Die Auszahladresse wird mit der Konfiguration exportiert; importierte Adressänderungen werden nicht automatisch übernommen.")}</p>
      {note ? <Message tone={note.tone}>{note.text}</Message> : null}
      {list.error ? <Message tone="bad">{list.error}</Message> : null}
      <Table head={[{ text: tr("Name") }, { text: tr("Erstellt") }, { text: tr("Größe"), num: true }, { text: "" }]}
        rows={(list.data?.backups ?? []).map((b) => [b.name, formatTime(b.created), formatBytes(b.size), <button key="r" className="link" onClick={() => { setError(null); setRestoring(b.name); }}>{tr("Wiederherstellen …")}</button>])}
        empty={tr("Noch keine Sicherung.")} />
      <div className="row" style={{ marginTop: ".75rem" }}>
        <button className="btn secondary" onClick={() => void exportConfig()}>{tr("Konfiguration exportieren")}</button>
        <label className="btn secondary">{tr("Konfiguration importieren")}<input type="file" accept="application/json,.json" hidden onChange={(e: { target: { files: FileList | null } }) => void importConfig(e.target.files?.[0])} /></label>
      </div>
      {restoring ? (
        <Confirm title={tr("Sicherung wiederherstellen")} danger confirmText={tr("Alles ersetzen und wiederherstellen")} busy={busy} onConfirm={() => void restore()} onCancel={() => setRestoring(null)}>
          <p><Rich text={tr("„{name}“ ersetzt <strong>alle</strong> aktuellen Pool-Daten (Einstellungen, Blockhistorie, Statistik). Das kann nicht rückgängig gemacht werden.", { name: restoring })} /></p>
          {error ? <Message tone="bad">{error}</Message> : null}
        </Confirm>
      ) : null}
    </Panel>
  );
}

export function Settings() {
  const { api } = useApp();
  const s = useLoad(() => api.settings(), [api], 0);
  if (s.error && !s.data) return <Message tone="bad">{s.error}</Message>;
  if (!s.data) return <Loading what={tr("Einstellungen")} />;
  return (
    <>
      <PayoutSection data={s.data} reload={s.reload} />
      <SettingsForm data={s.data} reload={s.reload} />
      <BackupSection reload={s.reload} />
      <Panel title={tr("Zugriff und Sicherheit")}>
        <p><Rich text={tr("Dieses Dashboard hat <strong>kein Passwort</strong>. Jeder, der es im Netzwerk erreichen kann, darf Einstellungen ändern, auch die Auszahladresse.")} /></p>
        <ul className="plain">
          <li>{tr("Betreibe den Pool nur im eigenen Heimnetz und gib den Dashboard-Port (8781) nie im Router frei.")}</li>
          <li>{tr("Für die Miner genügt der Stratum-Port. Das Dashboard braucht keine Freigabe nach außen.")}</li>
          <li>{tr("Eine geänderte Auszahladresse verlangt eine Bestätigung und wird im Ereignisprotokoll festgehalten.")}</li>
          <li>{tr("Anfragen von fremden Webseiten und fremden Hostnamen werden abgewiesen.")}</li>
        </ul>
      </Panel>
    </>
  );
}
