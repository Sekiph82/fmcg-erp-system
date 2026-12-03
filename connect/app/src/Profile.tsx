import { useState } from "react";
import { Button } from "@vector-im/compound-web";
import { getClient, logout } from "./matrix";
import { LANG_NAMES, type Lang, getLang, setLang, t, useLang } from "./i18n";
import { useClientTick } from "./rooms";

export default function Profile({ onSignedOut }: { onSignedOut: () => void }) {
  useLang(); useClientTick();
  const c = getClient()!;
  const me = c.getUser(c.getUserId()!);
  const [name, setName] = useState(me?.displayName ?? "");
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
            <li key={u}><span>{c.getUser(u)?.displayName || "…"}</span>
              <Button size="md" kind="secondary" onClick={() => c.setIgnoredUsers(blocked.filter((x) => x !== u))}>{t("chat.unblock")}</Button></li>))}</ul>
        )}
      </div>
      <div className="card"><a href="/element/">{t("profile.security")}</a></div>
      <Button kind="secondary" destructive onClick={async () => { await logout(); onSignedOut(); }}>{t("profile.signOut")}</Button>
    </section>
  );
}
