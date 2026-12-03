"use client";
// M57.S03.T003 staff UI: FormuLab/PackLab service accounts, registered desktops and company-IdP links (users.view / users.edit).
import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { apiClient } from "@/lib/api";
import { usersApi } from "@/lib/users";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { tx } from "@/lib/i18n/core";

type SA = { id: string; name: string; client_id: string; app: string; scopes: string[]; is_active: boolean };
type Device = { id: string; user_id: string; username?: string; app: string; name: string; created_at: string; last_seen_at: string | null; revoked_at: string | null };
type Link = { id: string; user_id: string; username?: string; issuer: string; subject: string };
const err = (e: unknown) => { const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail; return typeof d === "string" ? d : tx("Something went wrong."); };
const APPS: Record<string, string> = { formulab: "FormuLab", packlab: "PackLab" };   // product names, not translated
const when =(v: string | null) => (v ? new Date(v).toLocaleString() : "—");

function Access() {
  const [scopes, setScopes] = useState<Record<string, string>>({});
  const [accounts, setAccounts] = useState<SA[]>([]);
  const [devices, setDevices] = useState<Device[]>([]);
  const [links, setLinks] = useState<Link[]>([]);
  const [msg, setMsg] = useState<string | null>(null);
  const [form, setForm] = useState({ name: "", client_id: "", app: "formulab", scopes: [] as string[] });
  const [q, setQ] = useState("");
  const [found, setFound] = useState<{ id: string; username: string; full_name: string }[]>([]);
  const [link, setLink] = useState({ user_id: "", issuer: "", subject: "" });
  const load = useCallback(() => {
    apiClient.get("/api/v1/identity/service-scopes").then((r) => setScopes(r.data)).catch(() => undefined);
    apiClient.get("/api/v1/identity/service-accounts").then((r) => setAccounts(r.data)).catch((e) => setMsg(err(e)));
    apiClient.get("/api/v1/identity/devices/all").then((r) => setDevices(r.data)).catch(() => setDevices([]));
    apiClient.get("/api/v1/identity/links").then((r) => setLinks(r.data)).catch(() => setLinks([]));
  }, []);
  useEffect(() => { load(); }, [load]);
  const done = (text: string) => () => { setMsg(text); load(); };
  const create = () => apiClient.post("/api/v1/identity/service-accounts", form)
    .then(done(tx("Service account created."))).then(() => setForm({ name: "", client_id: "", app: "formulab", scopes: [] })).catch((e) => setMsg(err(e)));
  const patch = (a: SA, body: Partial<SA>) => apiClient.patch(`/api/v1/identity/service-accounts/${a.id}`, body).then(done(tx("Saved."))).catch((e) => setMsg(err(e)));
  const toggleScope = (a: SA, s: string) => { const next = a.scopes.includes(s) ? a.scopes.filter((x) => x !== s) : [...a.scopes, s]; if (next.length) patch(a, { scopes: next }); };
  const revoke = (d: Device) => window.confirm(tx("Revoke device {name}? The desktop must be registered again.", { name: d.name })) &&
    apiClient.post(`/api/v1/identity/devices/${d.id}/revoke`).then(done(tx("Device revoked."))).catch((e) => setMsg(err(e)));
  const find = () => usersApi.list({ search: q, limit: 10, is_active: true }).then((r) => setFound(r.items as unknown as typeof found)).catch((e) => setMsg(err(e)));
  const addLink = () => apiClient.post("/api/v1/identity/links", link).then(done(tx("Identity linked."))).then(() => setLink({ user_id: "", issuer: link.issuer, subject: "" })).catch((e) => setMsg(err(e)));

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-5 text-sm">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("FormuLab and PackLab access")}</h1>
        <p className="text-gray-500 mt-1">{tx("Servers sign in as service accounts with explicit scopes and one company; people sign in at the company identity provider from a registered desktop. Every change is audited.")}{" "}
          <Link className="underline" href="/dashboard/security/ecosystem-sync">{tx("Sync health and pending proposals")}</Link></p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="service-accounts">
        <h2 className="font-semibold">{tx("Service accounts")}</h2>
        <div className="overflow-x-auto"><table className="text-xs w-full"><thead><tr className="text-left"><th>{tx("Name")}</th><th>{tx("Client ID")}</th><th>{tx("App")}</th><th>{tx("Scopes")}</th><th>{tx("Status")}</th></tr></thead>
          <tbody>{accounts.map((a) => <tr key={a.id} className="border-t align-top"><td className="py-1">{a.name}</td><td className="font-mono">{a.client_id}</td><td>{a.app}</td>
            <td>{Object.keys(scopes).map((s) => <label key={s} className="mr-2 whitespace-nowrap"><PermissionGuard permission="users.edit" fallback={<span>{a.scopes.includes(s) ? `✓ ${s}` : ""}</span>}>
              <input type="checkbox" aria-label={tx("{scope} for {name}", { scope: s, name: a.name })} checked={a.scopes.includes(s)} onChange={() => toggleScope(a, s)} /> {s}</PermissionGuard></label>)}</td>
            <td>{a.is_active ? tx("Active") : tx("Disabled")} <PermissionGuard permission="users.edit"><button className="underline ml-1" onClick={() => patch(a, { is_active: !a.is_active })}>{a.is_active ? tx("Disable") : tx("Enable")}</button></PermissionGuard></td></tr>)}</tbody></table></div>
        <PermissionGuard permission="users.edit">
          <div data-testid="m52-users-edit" className="flex flex-wrap gap-2 items-end border-t pt-2">
            <input aria-label={tx("Name")} className="border rounded px-2 py-1" placeholder={tx("Name, e.g. FormuLab server")} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <input aria-label={tx("Client ID")} className="border rounded px-2 py-1 font-mono" placeholder={tx("IdP client ID")} value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })} />
            <select aria-label={tx("App")} className="border rounded px-2 py-1" value={form.app} onChange={(e) => setForm({ ...form, app: e.target.value })}>
              {Object.entries(APPS).map(([v, label]) => <option key={v} value={v}>{label}</option>)}</select>
            <span className="text-xs">{Object.entries(scopes).map(([s, d]) => <label key={s} className="mr-2" title={d}><input type="checkbox" checked={form.scopes.includes(s)}
              onChange={() => setForm({ ...form, scopes: form.scopes.includes(s) ? form.scopes.filter((x) => x !== s) : [...form.scopes, s] })} /> {s}</label>)}</span>
            <button className="bg-indigo-700 text-white rounded px-3 py-1 disabled:opacity-40" disabled={!form.name || !form.client_id || !form.scopes.length} onClick={create}>{tx("Create service account")}</button>
          </div>
        </PermissionGuard>
      </section>

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="identity-devices">
        <h2 className="font-semibold">{tx("Registered desktops")}</h2>
        {devices.length === 0 && <p className="text-gray-500 text-xs">{tx("No desktop registered yet.")}</p>}
        <ul className="divide-y text-xs">{devices.map((d) => <li key={d.id} className="py-1 flex flex-wrap gap-2 items-center">
          <b>{d.name}</b><span>{d.app}</span><span>{d.username ?? d.user_id}</span><span className="text-gray-500">{tx("last seen {when}", { when: when(d.last_seen_at) })}</span>
          {d.revoked_at ? <span className="text-red-700">{tx("revoked {when}", { when: when(d.revoked_at) })}</span>
            : <PermissionGuard permission="users.edit"><button className="text-red-700 underline" onClick={() => revoke(d)}>{tx("Revoke")}</button></PermissionGuard>}</li>)}</ul>
      </section>

      <section className="bg-white rounded-xl border p-3 space-y-2" data-testid="identity-links">
        <h2 className="font-semibold">{tx("Company identity provider links")}</h2>
        <ul className="divide-y text-xs">{links.map((l) => <li key={l.id} className="py-1"><b>{l.username ?? l.user_id}</b> · {l.issuer} · <span className="font-mono">{l.subject}</span></li>)}</ul>
        <PermissionGuard permission="users.edit">
          <div className="flex flex-wrap gap-2 items-center border-t pt-2">
            <input aria-label={tx("Find user")} className="border rounded px-2 py-1" placeholder={tx("Name or username")} value={q} onChange={(e) => setQ(e.target.value)} />
            <button className="border rounded px-2" onClick={find}>{tx("Find")}</button>
            {found.map((u) => <button key={u.id} className={`border rounded px-2 text-xs ${link.user_id === u.id ? "bg-indigo-50" : ""}`} onClick={() => setLink({ ...link, user_id: u.id })}>{u.full_name} ({u.username})</button>)}
          </div>
          <div className="flex flex-wrap gap-2 items-center">
            <input aria-label={tx("Issuer")} className="border rounded px-2 py-1 flex-1" placeholder="https://idp.example.com/realms/povu" value={link.issuer} onChange={(e) => setLink({ ...link, issuer: e.target.value })} />
            <input aria-label={tx("Subject")} className="border rounded px-2 py-1 font-mono" placeholder={tx("IdP subject (sub)")} value={link.subject} onChange={(e) => setLink({ ...link, subject: e.target.value })} />
            <button className="bg-indigo-700 text-white rounded px-3 py-1 disabled:opacity-40" disabled={!link.user_id || link.issuer.length < 8 || !link.subject} onClick={addLink}>{tx("Link identity")}</button>
          </div>
        </PermissionGuard>
      </section>
    </div>
  );
}

export default function EcosystemAccessPage() {
  return <RequirePermission permission="users.view"><Access /></RequirePermission>;
}
