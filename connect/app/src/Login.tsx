import { useState } from "react";
import { Button } from "@vector-im/compound-web";
import { login, phoneLogin, phoneStart, ssoUrl } from "./matrix";
import { t, useLang, type Key } from "./i18n";

const failure = (x: unknown, wrong: Key) => {
  const status = (x as { httpStatus?: number }).httpStatus;
  return status === 403 || status === 401 ? t(wrong) : status === 429 ? t("login.too_many") : status === 503 ? t("login.phone_off") : t("login.offline");
};

export default function Login({ onDone }: { onDone: () => void }) {
  useLang();
  const [user, setUser] = useState("");
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [phoneMode, setPhoneMode] = useState(false);
  const [phone, setPhone] = useState("");
  const [code, setCode] = useState("");
  const [sent, setSent] = useState(false);
  const [supplier, setSupplier] = useState(false);

  const run = (f: () => Promise<void>, wrong: Key) => async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true); setErr("");
    try { await f(); } catch (x) { setErr(failure(x, wrong)); } finally { setBusy(false); }
  };

  const logo = <img className="login-logo" src="/povu-brand/connect/logo/povu-connect-logo.webp" alt="POVU CONNECT" />;

  if (phoneMode) return (
    <main className="login">
      {logo}
      {!sent ? (
        <form onSubmit={run(async () => { await phoneStart(phone.trim(), supplier); setSent(true); }, "login.code_wrong")} className="login-form">
          <label>{t("login.phone_number")}
            <input type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} required
              pattern="[+]?[0-9 ()\-]{9,20}" />
          </label>
          <label className="check"><input type="checkbox" checked={supplier} onChange={(e) => setSupplier(e.target.checked)} /> {t("login.supplier")}</label>
          {err && <p role="alert" className="error">{err}</p>}
          <Button kind="primary" size="lg" type="submit" disabled={busy}>{t("login.send_code")}</Button>
        </form>
      ) : (
        <form onSubmit={run(async () => { await phoneLogin(phone.trim(), code.trim(), supplier); onDone(); }, "login.code_wrong")} className="login-form">
          <p>{t("login.code_sent")}</p>
          <label>{t("login.code")}
            <input inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} required
              pattern="[0-9]{6}" maxLength={6} />
          </label>
          {err && <p role="alert" className="error">{err}</p>}
          <Button kind="primary" size="lg" type="submit" disabled={busy}>{busy ? t("login.busy") : t("login.submit")}</Button>
        </form>
      )}
      <div className="login-form">
        <Button kind="secondary" size="lg" onClick={() => { setPhoneMode(false); setSent(false); setCode(""); setErr(""); }}>{t("login.back")}</Button>
      </div>
    </main>
  );

  return (
    <main className="login">
      {logo}
      <div className="login-form">
        <Button kind="primary" size="lg" onClick={() => { window.location.href = ssoUrl(); }}>{t("login.sso")}</Button>
        <Button kind="secondary" size="lg" onClick={() => { setPhoneMode(true); setErr(""); }}>{t("login.phone")}</Button>
        <p className="login-or">{t("login.or")}</p>
      </div>
      <form onSubmit={run(async () => { await login(user.trim(), pw); onDone(); }, "login.failed")} className="login-form">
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
