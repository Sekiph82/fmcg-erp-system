"use client";
// M58.S01.T001 gate reader (kiosk). A USB/HID 2D reader types the card URL + Enter into the box; the camera button uses the same
// scanner as the warehouse screens. The server checks the card, the employee's fresh location at this site and records the punch.
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { RequirePermission } from "@/components/PermissionGuard";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";
import { gateApi, type Punch } from "@/lib/attendanceGate";
import { newRef } from "@/lib/field";
import { tx } from "@/lib/i18n/core";
import { apiErrorMessage } from "@/lib/qa-enterprise";

const KEY = "povu.gate.terminal";

function Reader() {
  const terms = useQuery({ queryKey: ["gate-terminals-active"], queryFn: gateApi.activeTerminals });
  const [terminal, setTerminal] = useState("");
  const [code, setCode] = useState("");
  const [last, setLast] = useState<Punch | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  const pend = useRef<{ code: string; ref: string } | null>(null);

  useEffect(() => { setTerminal(localStorage.getItem(KEY) ?? ""); }, []);
  useEffect(() => { box.current?.focus(); }, [terminal, last, err]);

  async function submit(text: string) {
    if (!terminal || !text.trim() || busy) return;
    setBusy(true); setErr(null); setLast(null);
    const c = text.trim();
    if (pend.current?.code !== c) pend.current = { code: c, ref: newRef() };   // a resend of the same card after a lost answer reuses its key
    try {
      setLast(await gateApi.scan({ terminal_id: terminal, code: c, request_id: pend.current.ref }));
      pend.current = null;
    } catch (e) {
      if ((e as { response?: unknown }).response) pend.current = null;     // the server answered: the next scan is a new punch
      setErr(apiErrorMessage(e));
    } finally {
      setBusy(false); setCode("");
    }
  }

  const t = terms.data?.find((x) => x.id === terminal);
  return (
    <div className="space-y-4 max-w-2xl">
      <div>
        <h1 className="text-2xl font-bold">{tx("Gate reader")}</h1>
        <p className="text-sm text-slate-500">{tx("Scan the employee's business card QR after they verified their location on their phone.")}</p>
      </div>
      <label className="block text-sm">
        <span className="text-slate-600">{tx("This reader")}</span>
        <select value={terminal} onChange={(e) => { setTerminal(e.target.value); localStorage.setItem(KEY, e.target.value); }}
                className="mt-1 block w-full border rounded px-3 py-2 bg-white text-gray-900">
          <option value="">{tx("Choose the reader at this gate")}</option>
          {terms.data?.map((x) => <option key={x.id} value={x.id}>{x.site} · {x.name} ({x.direction === "IN" ? tx("Entry") : tx("Exit")})</option>)}
        </select>
      </label>
      {t && (
        <div className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
          <form onSubmit={(e) => { e.preventDefault(); submit(code); }} className="flex gap-2">
            <input ref={box} value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off"
                   aria-label={tx("Scanned card")} placeholder={tx("Scan a card…")}
                   className="flex-1 border rounded px-3 py-2 text-base" />
            <BarcodeScanButton onScan={submit} label={tx("Camera")} />
          </form>
          {busy && <p className="text-sm text-slate-500">{tx("Checking…")}</p>}
          {err && <p className="text-base rounded bg-red-50 text-red-700 p-3" role="alert">{err}</p>}
          {last && (
            <div className="flex items-center gap-4 rounded bg-green-50 p-3" role="status">
              {last.photo ? <img src={last.photo} alt="" className="w-20 h-20 rounded object-cover" />
                : <div className="w-20 h-20 rounded bg-slate-200" aria-hidden />}
              <div>
                <p className="text-lg font-semibold text-green-900">{last.employee}</p>
                <p className="text-sm text-green-800">{last.direction === "IN" ? tx("Entry recorded") : tx("Exit recorded")} · {last.punched_at.slice(11, 16)} · {last.site}</p>
                <p className="text-xs text-slate-500">{tx("Check the face matches the photo.")}</p>
                {(last.gps_flags?.length ?? 0) > 0 && (
                  <p className="text-sm text-amber-800" role="alert">{tx("Location looks unusual. The punch is recorded and HR will review it.")}</p>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function GateReaderPage() {
  return <RequirePermission permission="hr.attendance_scan"><Reader /></RequirePermission>;
}
