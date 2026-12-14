// Field app per-screen timing (P-5, Kenya pilot): how long each screen took on the rep's phone, the KB it pulled and the
// network type the phone reports. Kept on the phone and sent in batches to /field/timings; supervisors read the summary.
import { useEffect, useRef, useState } from "react";
import { apiFetch } from "@/lib/api";

type Timing = { screen: string; ms: number; kb: number; requests: number; net?: string; downlink?: number; rtt?: number; saved_copy: boolean; at: string };
const KEY = "povu.field.timings";
const MAX_KEPT = 200;   // without network for long, the oldest go first
const BATCH = 50;       // the server takes at most 50 per call
const SELF = "/field/timings";

function readAll(): Timing[] {
  try { return JSON.parse(localStorage.getItem(KEY) ?? "[]") as Timing[]; } catch { return []; }
}
function writeAll(v: Timing[]) {
  try { localStorage.setItem(KEY, JSON.stringify(v.slice(-MAX_KEPT))); } catch { /* storage full: timings are not worth more than work */ }
}

type Conn = { effectiveType?: string; downlink?: number; rtt?: number };
function network() {
  const c = (typeof navigator !== "undefined" ? (navigator as Navigator & { connection?: Conn }).connection : undefined);
  if (!c) return {};   // Safari / iPhone: the browser does not say
  return {
    net: ["slow-2g", "2g", "3g", "4g"].includes(c.effectiveType ?? "") ? c.effectiveType : undefined,
    downlink: typeof c.downlink === "number" ? c.downlink : undefined,
    rtt: typeof c.rtt === "number" ? c.rtt : undefined,
  };
}

let bufferSet = false;
/** Network bytes and requests that started at or after t0 (ms since the page opened); the timing upload itself is left out. */
function since(t0: number, withPage = false) {
  if (!bufferSet) {   // the browser keeps 150 entries by default; a long day on one page needs more
    bufferSet = true;
    performance.setResourceTimingBufferSize?.(2000);
    performance.addEventListener?.("resourcetimingbufferfull", () => performance.clearResourceTimings());
  }
  let bytes = 0, n = 0;
  for (const e of performance.getEntriesByType("resource") as PerformanceResourceTiming[]) {
    if (e.startTime < t0 || e.name.includes(SELF)) continue;
    bytes += e.transferSize || 0; n++;
  }
  if (withPage) {
    const nav = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
    if (nav) { bytes += nav.transferSize || 0; n++; }
  }
  return { kb: Math.round(bytes / 102.4) / 10, requests: n };
}

/** Record one timing: from t0 (performance.now() when the screen opened or the send began) to now. */
export function recordTiming(screen: string, t0: number, savedCopy = false, withPage = false) {
  if (typeof window === "undefined" || typeof performance === "undefined") return;
  const t: Timing = { screen, ms: Math.round(performance.now() - t0), ...since(t0, withPage), ...network(), saved_copy: savedCopy, at: new Date().toISOString() };
  const all = readAll(); all.push(t); writeAll(all);
  if (all.length >= BATCH) void flushTimings();
}

/** Time a screen from when it opened until `ready` turns true (its data is on screen); once per opening. */
export function useScreenTiming(screen: string, ready: boolean, savedCopy = false) {
  const [t0] = useState(() => (typeof performance !== "undefined" ? performance.now() : 0));
  const done = useRef(false);
  useEffect(() => {
    if (!ready || done.current) return;
    done.current = true;
    recordTiming(screen, t0, savedCopy);
  }, [ready, screen, savedCopy, t0]);
}

let flushing = false;
/** Send what is kept (with network only); what the server took is removed. */
export async function flushTimings() {
  if (flushing || typeof navigator === "undefined" || navigator.onLine === false) return;
  const batch = readAll().slice(0, BATCH);
  if (!batch.length) return;
  flushing = true;
  try {
    const res = await apiFetch(`/api/v1${SELF}`, { method: "POST", keepalive: true, headers: { "Content-Type": "application/json" }, body: JSON.stringify({ items: batch }) });
    if (res.ok || res.status === 422) {   // 422: a bad entry would block the rest forever, so it is dropped too
      const sent = new Set(batch.map((t) => t.at + t.screen));
      writeAll(readAll().filter((t) => !sent.has(t.at + t.screen)));
    }
  } catch { /* no network: try again later */ } finally { flushing = false; }
}

/** While the field app is open: send every minute and when the phone hides the app. */
export function useTimingUpload() {
  useEffect(() => {
    const id = window.setInterval(() => void flushTimings(), 60000);
    const hide = () => { if (document.visibilityState === "hidden") void flushTimings(); };
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("online", flushTimings);
    return () => { window.clearInterval(id); document.removeEventListener("visibilitychange", hide); window.removeEventListener("online", flushTimings); };
  }, []);
}
