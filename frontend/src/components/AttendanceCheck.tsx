"use client";
// M58.S01.T001: on the employee's own card page. One fresh GPS fix, sent once when the button is pressed; then the employee shows
// the same card QR (below) to the company's gate reader within two minutes. No new QR, no continuous location.
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { gateApi } from "@/lib/attendanceGate";
import { positionFix } from "@/lib/field";
import { tx } from "@/lib/i18n/core";
import { apiErrorMessage } from "@/lib/qa-enterprise";

export function AttendanceCheck() {
  const me = useQuery({ queryKey: ["gate-me"], queryFn: gateApi.me, retry: false });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [until, setUntil] = useState<{ site: string; at: number } | null>(null);
  const [left, setLeft] = useState(0);

  useEffect(() => {
    if (!until) return;
    const t = setInterval(() => {
      const s = Math.max(0, Math.round((until.at - Date.now()) / 1000));
      setLeft(s);
      if (s === 0) { setUntil(null); me.refetch(); }
    }, 1000);
    return () => clearInterval(t);
  }, [until, me]);

  if (me.isError) return null;   // not an employee with a live card: nothing to show

  async function verify() {
    setBusy(true); setMsg(null);
    const f = await positionFix(0);
    if ("error" in f) {
      setBusy(false);
      setMsg(f.error === "denied" ? tx("Location is blocked. Allow location for this site in your browser, or ask HR for an exception.")
        : tx("Location is not available on this device. Ask HR for an exception."));
      return;
    }
    try {
      const r = await gateApi.location({ lat: f.lat, lng: f.lng, accuracy_m: f.accuracy, fix_at: new Date(f.at).toISOString() });
      setUntil({ site: r.site, at: Date.now() + r.seconds * 1000 });
      setLeft(r.seconds);
    } catch (e) {
      setMsg(apiErrorMessage(e));
    } finally {
      setBusy(false);
    }
  }

  const days = me.data?.days ?? [];
  return (
    <div className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">{tx("Attendance at the gate")}</h2>
        <button onClick={verify} disabled={busy}
                className="px-4 py-2 rounded-md bg-indigo-600 text-white text-sm font-medium disabled:opacity-50">
          {busy ? tx("Checking location…") : tx("Verify my location")}
        </button>
      </div>
      <p className="text-xs text-slate-500">{me.data ? tx(me.data.notice) : null}</p>
      {until && (
        <p className="text-sm rounded bg-green-50 text-green-800 p-2" role="status">
          {tx("Location confirmed at {site}. Show your QR code below to the gate reader within {s} seconds.", { site: until.site, s: left })}
        </p>
      )}
      {msg && <p className="text-sm rounded bg-red-50 text-red-700 p-2" role="alert">{msg}</p>}
      {days.length > 0 && (
        <table className="w-full text-sm">
          <thead><tr className="text-left text-slate-500">
            <th className="py-1">{tx("Day")}</th><th>{tx("In")}</th><th>{tx("Out")}</th><th>{tx("Worked")}</th><th>{tx("Late")}</th>
          </tr></thead>
          <tbody>{days.slice(0, 7).map((d) => (
            <tr key={d.work_date} className="border-t">
              <td className="py-1">{d.work_date}</td><td>{d.first_in?.slice(11, 16) ?? "—"}</td><td>{d.last_out?.slice(11, 16) ?? "—"}</td>
              <td>{`${Math.floor(d.worked_minutes / 60)}h ${d.worked_minutes % 60}m`}</td><td>{d.late_minutes ? `${d.late_minutes} min` : "—"}</td>
            </tr>))}
          </tbody>
        </table>
      )}
    </div>
  );
}
