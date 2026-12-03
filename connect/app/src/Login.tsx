import { useState } from "react";
import { Button } from "@vector-im/compound-web";
import { login, ssoUrl } from "./matrix";
import { t, useLang } from "./i18n";

export default function Login({ onDone }: { onDone: () => void }) {
  useLang();
  const [user, setUser] = useState("");
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await login(user.trim(), pw); onDone(); }
    catch (x) {
      const status = (x as { httpStatus?: number }).httpStatus;
      setErr(status === 403 || status === 401 ? t("login.failed") : t("login.offline"));
    } finally { setBusy(false); }
  };

  return (
    <main className="login">
      <img className="login-logo" src="/povu-brand/connect/logo/povu-connect-logo.webp" alt="POVU CONNECT" />
      <div className="login-form">
        <Button kind="primary" size="lg" onClick={() => { window.location.href = ssoUrl(); }}>{t("login.sso")}</Button>
        <p className="login-or">{t("login.or")}</p>
      </div>
      <form onSubmit={submit} className="login-form">
        <label>{t("login.username")}
          <input autoComplete="username" value={user} onChange={(e) => setUser(e.target.value)} required />
        </label>
        <label>{t("login.password")}
          <input type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} required />
        </label>
        {err && <p role="alert" className="error">{err}</p>}
        <Button kind="secondary" size="lg" type="submit" disabled={busy}>{busy ? t("login.busy") : t("login.submit")}</Button>
      </form>
    </main>
  );
}
