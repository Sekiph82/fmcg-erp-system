"use client";
// M58.S01.T001 gate reader (kiosk). A USB/HID 2D reader types the card URL + Enter into the box; the camera button uses the same
// scanner as the warehouse screens. The server checks the card, the employee's fresh location at this site and records the punch.
// M58.S01.T002 (owner 2026-12-21): the page works only on the device paired with HR's one-time code (docs/ATTENDANCE_READER_IT_GUIDE.md).
import { useEffect, useRef, useState } from "react";
import { RequirePermission } from "@/components/PermissionGuard";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";
import { gateApi, type Punch, type Terminal } from "@/lib/attendanceGate";
import { newRef } from "@/lib/field";
import { tx } from "@/lib/i18n/core";
import { apiErrorMessage } from "@/lib/qa-enterprise";

const KEY = "povu.gate.device";   // { terminal, device_key } of this device's pairing
type Pairing = { terminal: Terminal; device_key: string };

function readPairing(): Pairing | null {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "null"); } catch { return null; }
}

function PairForm({ onPaired }: { onPaired: (p: Pairing) => void }) {
  const [code, setCode] = useState("");
  const [label, setLabel] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  async function pair() {
    setBusy(true); setErr(null);
    try {
      const p = await gateApi.pair({ code: code.trim(), device_label: label.trim() });
      localStorage.setItem(KEY, JSON.stringify(p));
      onPaired(p);
    } catch (e) { setErr(apiErrorMessage(e)); } finally { setBusy(false); }
  }
  return (
    <form onSubmit={(e) => { e.preventDefault(); pair(); }} className="bg-white text-gray-900 border rounded-lg p-4 space-y-3">
      <p className="text-sm">{tx("This device is not paired with a reader. Ask HR for a pairing code for this gate, then type it here.")}</p>
      <label className="block text-sm"><span className="text-slate-600">{tx("Pairing code")}</span>
        <input value={code} onChange={(e) => setCode(e.target.value)} autoComplete="off" required minLength={8} maxLength={20}
               className="mt-1 block w-full border rounded px-3 py-2 uppercase tracking-widest" />
      </label>
      <label className="block text-sm"><span className="text-slate-600">{tx("Device name (asset tag)")}</span>
        <input value={label} onChange={(e) => setLabel(e.target.value)} required maxLength={120}
               className="mt-1 block w-full border rounded px-3 py-2" />
      </label>
      <button className="px-3 py-2 rounded bg-indigo-600 text-white text-sm" disabled={busy}>{tx("Pair this device")}</button>
      {err && <p className="text-sm rounded bg-red-50 text-red-700 p-2" role="alert">{err}</p>}
    </form>
  );
}

function Reader() {
  const [pairing, setPairing] = useState<Pairing | null>(null);
  const [ready, setReady] = useState(false);
  const [code, setCode] = useState("");
  const [last, setLast] = useState<Punch | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  const pend = useRef<{ code: string; ref: string } | null>(null);

  useEffect(() => { localStorage.removeItem("povu.gate.terminal"); setPairing(readPairing()); setReady(true); }, []);
  useEffect(() => { box.current?.focus(); }, [pairing, last, err]);

  async function submit(text: string) {
    if (!pairing || !text.trim() || busy) return;
    setBusy(true); setErr(null); setLast(null);
    const c = text.trim();
    if (pend.current?.code !== c) pend.current = { code: c, ref: newRef() };   // a resend of the same card after a lost answer reuses its key
    try {
      setLast(await gateApi.scan({ terminal_id: pairing.terminal.id, code: c, request_id: pend.current.ref, device_key: pairing.device_key }));
      pend.current = null;
    } catch (e) {
      if ((e as { response?: unknown }).response) pend.current = null;     // the server answered: the next scan is a new punch
      setErr(apiErrorMessage(e));
    } finally {
      setBusy(false); setCode("");
    }
  }

  const t = pairing?.terminal;
  const forget = () => { localStorage.removeItem(KEY); setPairing(null); setLast(null); setErr(null); };
  return (
    <div className="space-y-4 max-w-2xl">
      <div>
        <h1 className="text-2xl font-bold">{tx("Gate reader")}</h1>
        <p className="text-sm text-slate-500">{tx("Scan the employee's business card QR after they verified their location on their phone.")}</p>
      </div>
      {ready && !t && <PairForm onPaired={setPairing} />}
      {t && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
          <span>{tx("This device is the reader {reader}.", { reader: `${t.site ?? ""} · ${t.name} (${t.direction === "IN" ? tx("Entry") : tx("Exit")})` })}</span>
          <button type="button" className="text-slate-500 underline" onClick={forget}>{tx("Forget the pairing on this device")}</button>
        </div>
      )}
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
