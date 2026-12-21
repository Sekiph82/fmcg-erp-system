"use client";
// M58.S01.T001 HR view of gate attendance: daily report (worked, breaks, late, early, overtime to approve, absences), manager
// exceptions (GPS failure, no phone, corrections; a second person approves), sites with geofence/time zone and readers.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RequirePermission } from "@/components/PermissionGuard";
import { gateApi } from "@/lib/attendanceGate";
import { hrApi } from "@/lib/hr";
import { tx } from "@/lib/i18n/core";
import { apiErrorMessage } from "@/lib/qa-enterprise";

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;   // local day, not UTC
const hm = (m?: number) => (m ? `${Math.floor(m / 60)}h ${m % 60}m` : "—");
const input = "border rounded px-2 py-1 bg-white text-gray-900";

function Report() {
  const [start, setStart] = useState(iso(new Date(Date.now() - 6 * 864e5)));
  const [end, setEnd] = useState(iso(new Date()));
  const q = useQuery({ queryKey: ["gate-report", start, end], queryFn: () => gateApi.report(start, end) });
  return (
    <section className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
      <div className="flex flex-wrap items-end gap-2">
        <h2 className="font-semibold mr-auto">{tx("Daily attendance")}</h2>
        <input type="date" aria-label={tx("From")} value={start} onChange={(e) => setStart(e.target.value)} className={input} />
        <input type="date" aria-label={tx("To")} value={end} onChange={(e) => setEnd(e.target.value)} className={input} />
      </div>
      {q.isError && <p className="text-sm text-red-700">{apiErrorMessage(q.error)}</p>}
      <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate-500">
            <th className="py-1">{tx("Employee")}</th><th>{tx("Day")}</th><th>{tx("Status")}</th><th>{tx("In")}</th><th>{tx("Out")}</th>
            <th>{tx("Worked")}</th><th>{tx("Breaks")}</th><th>{tx("Late")}</th><th>{tx("Early")}</th><th>{tx("Overtime to approve")}</th><th>{tx("Notes")}</th>
          </tr></thead>
          <tbody>{(q.data ?? []).map((r) => (
            <tr key={`${r.employee_id}-${r.work_date}`} className="border-t">
              <td className="py-1">{r.employee}</td><td>{r.work_date}</td>
              <td>{r.status === "WORKED" ? tx("Worked") : r.status === "LEAVE" ? tx("Leave") : tx("Absent")}</td>
              <td>{r.first_in?.slice(11, 16) ?? "—"}</td><td>{r.last_out?.slice(11, 16) ?? "—"}</td>
              <td>{hm(r.worked_minutes)}</td><td>{hm(r.break_minutes)}</td><td>{r.late_minutes ? `${r.late_minutes} min` : "—"}</td>
              <td>{r.early_minutes ? `${r.early_minutes} min` : "—"}</td><td>{hm(r.overtime_candidate_minutes)}</td>
              <td className="text-xs text-amber-700">{r.flags?.join(", ")}</td>
            </tr>))}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-slate-500">{tx("Overtime is paid only after the employee's timesheet is approved; nothing is deducted automatically.")}</p>
    </section>
  );
}

function Exceptions() {
  const qc = useQueryClient();
  const [msg, setMsg] = useState<string | null>(null);
  const list = useQuery({ queryKey: ["gate-exceptions"], queryFn: () => gateApi.exceptions() });
  const emps = useQuery({ queryKey: ["hr-employees-active"], queryFn: () => hrApi.listEmployees({ status: "ACTIVE" }) });
  const sites = useQuery({ queryKey: ["gate-sites"], queryFn: gateApi.sites });
  const [f, setF] = useState({ employee_id: "", site_id: "", direction: "IN", at: "", reason: "" });
  const done = () => { qc.invalidateQueries({ queryKey: ["gate-exceptions"] }); qc.invalidateQueries({ queryKey: ["gate-report"] }); qc.invalidateQueries({ queryKey: ["gate-punches"] }); };
  const add = useMutation({
    mutationFn: () => gateApi.requestException({ kind: "ADD", employee_id: f.employee_id, site_id: f.site_id, direction: f.direction,
                                                  punched_at: new Date(f.at).toISOString(), reason: f.reason }),
    onSuccess: () => { setMsg(tx("Sent for approval.")); setF({ ...f, reason: "" }); done(); }, onError: (e) => setMsg(apiErrorMessage(e)),
  });
  const decide = useMutation({ mutationFn: ({ id, d }: { id: string; d: "approve" | "reject" }) => gateApi.decide(id, d),
                               onSuccess: done, onError: (e) => setMsg(apiErrorMessage(e)) });
  const name = (id: string) => emps.data?.find((e) => e.id === id)?.full_name ?? id.slice(0, 8);
  const punches = useQuery({ queryKey: ["gate-punches", f.employee_id], enabled: !!f.employee_id,
                             queryFn: () => gateApi.punches(f.employee_id, iso(new Date(Date.now() - 7 * 864e5)), iso(new Date())) });
  const voidP = useMutation({
    mutationFn: (punchId: string) => gateApi.requestException({ kind: "VOID", employee_id: f.employee_id, punch_id: punchId, reason: f.reason }),
    onSuccess: () => { setMsg(tx("Sent for approval.")); done(); }, onError: (e) => setMsg(apiErrorMessage(e)),
  });
  return (
    <section className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
      <h2 className="font-semibold">{tx("Exceptions")}</h2>
      <p className="text-xs text-slate-500">{tx("For a phone without GPS, no phone, or a wrong punch. Another manager approves.")}</p>
      <form className="flex flex-wrap gap-2 items-end" onSubmit={(e) => { e.preventDefault(); add.mutate(); }}>
        <select aria-label={tx("Employee")} value={f.employee_id} onChange={(e) => setF({ ...f, employee_id: e.target.value })} className={input} required>
          <option value="">{tx("Employee")}</option>
          {emps.data?.map((e) => <option key={e.id} value={e.id}>{e.full_name}</option>)}
        </select>
        <select aria-label={tx("Site")} value={f.site_id} onChange={(e) => setF({ ...f, site_id: e.target.value })} className={input} required>
          <option value="">{tx("Site")}</option>
          {sites.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <select aria-label={tx("Direction")} value={f.direction} onChange={(e) => setF({ ...f, direction: e.target.value })} className={input}>
          <option value="IN">{tx("Entry")}</option><option value="OUT">{tx("Exit")}</option>
        </select>
        <input type="datetime-local" aria-label={tx("Time")} value={f.at} onChange={(e) => setF({ ...f, at: e.target.value })} className={input} required />
        <input aria-label={tx("Reason")} placeholder={tx("Reason")} value={f.reason} minLength={5}
               onChange={(e) => setF({ ...f, reason: e.target.value })} className={`${input} flex-1 min-w-[12rem]`} required />
        <button className="px-3 py-1.5 rounded bg-indigo-600 text-white text-sm" disabled={add.isPending}>{tx("Request manual punch")}</button>
      </form>
      {f.employee_id && (punches.data ?? []).length > 0 && (
        <ul className="text-sm border rounded divide-y">{(punches.data ?? []).map((p) => (
          <li key={p.id} className="flex justify-between px-2 py-1">
            <span className={p.voided ? "line-through text-slate-400" : ""}>{`${p.direction === "IN" ? tx("Entry") : tx("Exit")} ${new Date(p.punched_at).toLocaleString()}`}</span>
            {!p.voided && <button type="button" className="text-red-700" disabled={voidP.isPending || f.reason.trim().length < 5}
                                  title={tx("Reason")} onClick={() => voidP.mutate(p.id)}>{tx("Void punch")}</button>}
          </li>))}
        </ul>)}
      {msg && <p className="text-sm text-slate-700" role="status">{msg}</p>}
      <table className="w-full text-sm">
        <thead><tr className="text-left text-slate-500"><th className="py-1">{tx("Employee")}</th><th>{tx("Type")}</th><th>{tx("Time")}</th><th>{tx("Reason")}</th><th>{tx("Status")}</th><th /></tr></thead>
        <tbody>{(list.data ?? []).map((x) => (
          <tr key={x.id} className="border-t">
            <td className="py-1">{name(x.employee_id)}</td>
            <td>{x.kind === "ADD" ? (x.direction === "IN" ? tx("Manual entry") : tx("Manual exit")) : tx("Void punch")}</td>
            <td>{x.punched_at ? new Date(x.punched_at).toLocaleString() : "—"}</td><td>{x.reason}</td>
            <td>{x.status === "PENDING" ? tx("Waiting for approval") : x.status === "APPROVED" ? tx("Approved") : tx("Rejected")}</td>
            <td className="text-right whitespace-nowrap">{x.status === "PENDING" && <>
              <button className="text-green-700 text-sm mr-3" onClick={() => decide.mutate({ id: x.id, d: "approve" })}>{tx("Approve")}</button>
              <button className="text-red-700 text-sm" onClick={() => decide.mutate({ id: x.id, d: "reject" })}>{tx("Reject")}</button></>}
            </td>
          </tr>))}
        </tbody>
      </table>
    </section>
  );
}

function Setup() {
  const qc = useQueryClient();
  const [msg, setMsg] = useState<string | null>(null);
  const sites = useQuery({ queryKey: ["gate-sites"], queryFn: gateApi.sites });
  const terms = useQuery({ queryKey: ["gate-terminals"], queryFn: gateApi.terminals });
  const [s, setS] = useState({ name: "", lat: "", lng: "", radius_m: "150", max_accuracy_m: "100", timezone: "Africa/Nairobi", trusted_networks: "" });
  const [t, setT] = useState({ site_id: "", name: "", direction: "IN" as "IN" | "OUT" });
  const ok = () => { setMsg(tx("Saved.")); qc.invalidateQueries({ queryKey: ["gate-sites"] }); qc.invalidateQueries({ queryKey: ["gate-terminals"] }); };
  const addSite = useMutation({ mutationFn: () => gateApi.saveSite({ name: s.name, lat: +s.lat, lng: +s.lng, radius_m: +s.radius_m,
    max_accuracy_m: +s.max_accuracy_m, timezone: s.timezone, is_active: true, trusted_networks: s.trusted_networks }), onSuccess: ok, onError: (e) => setMsg(apiErrorMessage(e)) });
  const addTerm = useMutation({ mutationFn: () => gateApi.saveTerminal({ ...t, is_active: true }), onSuccess: ok, onError: (e) => setMsg(apiErrorMessage(e)) });
  const [codes, setCodes] = useState<Record<string, { code: string; expires_at: string }>>({});
  const makeCode = useMutation({ mutationFn: (id: string) => gateApi.pairingCode(id).then((r) => ({ id, r })),
    onSuccess: ({ id, r }) => { setCodes((c) => ({ ...c, [id]: r })); qc.invalidateQueries({ queryKey: ["gate-terminals"] }); },
    onError: (e) => setMsg(apiErrorMessage(e)) });
  const unpair = useMutation({ mutationFn: (id: string) => gateApi.unpair(id), onSuccess: ok, onError: (e) => setMsg(apiErrorMessage(e)) });
  const toggle = useMutation({ mutationFn: (x: { id: string; site_id: string; name: string; direction: "IN" | "OUT"; is_active: boolean }) =>
    gateApi.saveTerminal({ site_id: x.site_id, name: x.name, direction: x.direction, is_active: !x.is_active }, x.id), onSuccess: ok,
    onError: (e) => setMsg(apiErrorMessage(e)) });
  return (
    <section className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
      <h2 className="font-semibold">{tx("Sites and readers")}</h2>
      <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); addSite.mutate(); }}>
        <input aria-label={tx("Site name")} placeholder={tx("Site name")} value={s.name} onChange={(e) => setS({ ...s, name: e.target.value })} className={input} required />
        <input aria-label={tx("Latitude")} placeholder={tx("Latitude")} inputMode="decimal" value={s.lat} onChange={(e) => setS({ ...s, lat: e.target.value })} className={`${input} w-28`} required />
        <input aria-label={tx("Longitude")} placeholder={tx("Longitude")} inputMode="decimal" value={s.lng} onChange={(e) => setS({ ...s, lng: e.target.value })} className={`${input} w-28`} required />
        <input aria-label={tx("Radius (m)")} type="number" value={s.radius_m} onChange={(e) => setS({ ...s, radius_m: e.target.value })} className={`${input} w-24`} />
        <input aria-label={tx("Max. GPS error (m)")} type="number" value={s.max_accuracy_m} onChange={(e) => setS({ ...s, max_accuracy_m: e.target.value })} className={`${input} w-24`} />
        <input aria-label={tx("Time zone")} value={s.timezone} onChange={(e) => setS({ ...s, timezone: e.target.value })} className={`${input} w-40`} />
        <input aria-label={tx("Site network (optional)")} placeholder={tx("Site network (optional)")} value={s.trusted_networks}
               title={tx("Public address or CIDR of the site Wi-Fi, e.g. 203.0.113.0/24. If set, location checks from other networks are refused.")}
               onChange={(e) => setS({ ...s, trusted_networks: e.target.value })} className={`${input} w-48`} />
        <button className="px-3 py-1.5 rounded bg-indigo-600 text-white text-sm">{tx("Add site")}</button>
      </form>
      <ul className="text-sm">{sites.data?.map((x) => <li key={x.id}>{`${x.name} · ${x.lat}, ${x.lng} · ${x.radius_m} m · ${x.timezone}${x.trusted_networks ? ` · ${x.trusted_networks}` : ""}`}</li>)}</ul>
      <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); addTerm.mutate(); }}>
        <select aria-label={tx("Site")} value={t.site_id} onChange={(e) => setT({ ...t, site_id: e.target.value })} className={input} required>
          <option value="">{tx("Site")}</option>
          {sites.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
        </select>
        <input aria-label={tx("Reader name")} placeholder={tx("Reader name")} value={t.name} onChange={(e) => setT({ ...t, name: e.target.value })} className={input} required />
        <select aria-label={tx("Direction")} value={t.direction} onChange={(e) => setT({ ...t, direction: e.target.value as "IN" | "OUT" })} className={input}>
          <option value="IN">{tx("Entry")}</option><option value="OUT">{tx("Exit")}</option>
        </select>
        <button className="px-3 py-1.5 rounded bg-indigo-600 text-white text-sm">{tx("Add reader")}</button>
      </form>
      <ul className="text-sm space-y-1">{terms.data?.map((x) => (
        <li key={x.id} className="flex flex-wrap gap-3">
          <span>{sites.data?.find((y) => y.id === x.site_id)?.name} · {x.name} · {x.direction === "IN" ? tx("Entry") : tx("Exit")} · {x.is_active ? tx("On") : tx("Off")}</span>
          <span className={x.device_paired ? "text-green-700" : "text-amber-700"}>
            {x.device_paired ? `${tx("Paired: {label}", { label: x.device_label ?? "" })}${x.device_bound_at ? ` (${new Date(x.device_bound_at).toLocaleDateString()})` : ""}` : tx("Not paired")}
          </span>
          <button className="text-indigo-600" onClick={() => toggle.mutate(x)}>{x.is_active ? tx("Switch off") : tx("Switch on")}</button>
          <button className="text-indigo-600" onClick={() => makeCode.mutate(x.id)} disabled={makeCode.isPending}>{tx("Pairing code")}</button>
          {x.device_paired && <button className="text-red-700" disabled={unpair.isPending}
            onClick={() => { if (window.confirm(tx("Unpair this reader's device? The reader stops recording until a device is paired again."))) unpair.mutate(x.id); }}>{tx("Unpair")}</button>}
          {codes[x.id] && <span className="w-full font-mono text-base" role="status">
            {tx("Pairing code {code}, valid until {time}. Type it on the gate device.", { code: codes[x.id].code, time: new Date(codes[x.id].expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) })}
          </span>}
        </li>))}
      </ul>
      {msg && <p className="text-sm text-slate-700" role="status">{msg}</p>}
    </section>
  );
}

export default function AttendanceGatePage() {
  return (
    <RequirePermission permission="hr.view">
      <div className="space-y-4">
        <div>
          <h1 className="text-2xl font-bold">{tx("Gate attendance")}</h1>
          <p className="text-sm text-slate-500">{tx("Employees verify their location on their phone and show their business card QR at the gate reader.")}</p>
        </div>
        <Report />
        <Exceptions />
        <Setup />
      </div>
    </RequirePermission>
  );
}
