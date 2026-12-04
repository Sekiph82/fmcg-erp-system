import { useEffect, useState } from "react";
import { Button } from "@vector-im/compound-web";
import { type BackupState, backupState, getClient, logout, restoreBackup, setupBackup } from "./matrix";
import { LANG_NAMES, type Lang, getLang, setLang, t, useLang } from "./i18n";
import { nameOf, useClientTick } from "./rooms";
import { disablePush, enablePush, pushOn, pushSupported } from "./push";

function Backup() {
  const [state, setState] = useState<BackupState>();
  const [input, setInput] = useState("");
  const [shownKey, setShownKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const refresh = () => backupState().then(setState, () => setState("unavailable"));
  useEffect(() => { refresh(); }, []);
  const run = async (work: () => Promise<void>, failMsg: string) => {
    setBusy(true); setMsg("");
    try { await work(); } catch (x) { console.warn(x); setMsg(failMsg); }
    setBusy(false); setInput(""); refresh();
  };
  if (!state) return null;
  return (
    <div className="card">
      <h2>{t("backup.title")}</h2>
      {shownKey ? (<>
        <p>{t("backup.saveKey")}</p>
        <code className="recovery-key">{shownKey}</code>
        <Button size="md" kind="secondary" onClick={() => navigator.clipboard.writeText(shownKey).then(() => setMsg(t("backup.copied")))}>{t("backup.copy")}</Button>
        <Button size="md" kind="primary" onClick={() => { setShownKey(""); setMsg(""); }}>{t("backup.done")}</Button>
      </>) : (<>
        <p className="muted">{t(`backup.${state}`)}</p>
        {state === "off" && (
          <form onSubmit={(e) => { e.preventDefault(); run(async () => setShownKey(await setupBackup(input)), t("backup.failed")); }}>
            <label>{t("backup.password")}<input type="password" autoComplete="current-password" value={input} onChange={(e) => setInput(e.target.value)} required /></label>
            <Button size="md" kind="primary" type="submit" disabled={busy}>{busy ? t("backup.busy") : t("backup.setup")}</Button>
          </form>)}
        {state === "locked" && (
          <form onSubmit={(e) => { e.preventDefault(); run(async () => { await restoreBackup(input); setMsg(t("backup.restored")); }, t("backup.wrongKey")); }}>
            <label>{t("backup.key")}<input autoComplete="off" spellCheck={false} value={input} onChange={(e) => setInput(e.target.value)} required /></label>
            <Button size="md" kind="primary" type="submit" disabled={busy}>{busy ? t("backup.busy") : t("backup.restore")}</Button>
          </form>)}
      </>)}
      {msg && <span role="status" className="muted">{msg}</span>}
    </div>
  );
}

function Push() {
  const [on, setOn] = useState<boolean>();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => { pushOn().then(setOn, () => setOn(false)); }, []);
  if (!pushSupported()) return <div className="card"><h2>{t("push.title")}</h2><p className="muted">{t("push.unsupported")}</p></div>;
  if (on === undefined) return null;
  const flip = async () => {
    setBusy(true); setMsg("");
    try { if (on) { await disablePush(); setOn(false); } else { await enablePush(getLang()); setOn(true); } }
    catch (x) { setMsg(Notification.permission === "denied" ? t("push.blocked") : t("push.failed")); console.warn(x); }
    setBusy(false);
  };
  return (
    <div className="card">
      <h2>{t("push.title")}</h2>
      <p className="muted">{on ? t("push.on") : t("push.off")}</p>
      <p className="muted">{t("push.private")}</p>
      <Button size="md" kind={on ? "secondary" : "primary"} disabled={busy} onClick={flip}>{on ? t("push.disable") : t("push.enable")}</Button>
      {msg && <span role="status" className="muted">{msg}</span>}
    </div>
  );
}

export default function Profile({ onSignedOut }: { onSignedOut: () => void }) {
  useLang(); useClientTick();
  const c = getClient()!;
  const me = c.getUser(c.getUserId()!);
  const [name, setName] = useState(me?.displayName && me.displayName !== me.userId ? me.displayName : "");   // the SDK falls back to the ID
  useEffect(() => {   // a new account's profile may not be in the sync yet: read it from the server
    c.getProfileInfo(c.getUserId()!).then((p) => setName((n) => n || p.displayname || "")).catch(() => {});
  }, []);
  const [note, setNote] = useState("");
  const blocked = c.getIgnoredUsers();

  const save = async (e: React.FormEvent) => {
    e.preventDefault(); setNote("");
    try { await c.setDisplayName(name.trim()); setNote(t("profile.saved")); } catch { setNote(t("error.generic")); }
  };

  return (
    <section className="profile">
      <form onSubmit={save} className="card">
        <label>{t("profile.name")}<input value={name} onChange={(e) => setName(e.target.value)} required maxLength={64} /></label>
        <Button size="md" kind="primary" type="submit">{t("profile.save")}</Button>
        {note && <span role="status" className="muted">{note}</span>}
      </form>
      <div className="card">
        <label>{t("profile.language")}
          <select value={getLang()} onChange={(e) => setLang(e.target.value as Lang)}>
            {Object.entries(LANG_NAMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
      </div>
      <div className="card">
        <h2>{t("profile.blocked")}</h2>
        {blocked.length === 0 ? <p className="muted">{t("profile.noneBlocked")}</p> : (
          <ul className="plain">{blocked.map((u) => (
            <li key={u}><span>{nameOf(u)}</span>
              <Button size="md" kind="secondary" onClick={() => c.setIgnoredUsers(blocked.filter((x) => x !== u))}>{t("chat.unblock")}</Button></li>))}</ul>
        )}
      </div>
      <Push />
      <Backup />
      <div className="card"><a href="/element/">{t("profile.security")}</a></div>
      <Button kind="secondary" destructive onClick={async () => { await logout(); onSignedOut(); }}>{t("profile.signOut")}</Button>
    </section>
  );
}
