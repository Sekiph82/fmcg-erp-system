// Field app client (staff session): rep "my day", orders, collections, driver trips, outlet audits, supervision.
import { useEffect } from "react";
import { apiFetch } from "@/lib/api";
import { enqueue, flushQueue, readQueue, setQueueUser, type Queued, type QueuedKind } from "@/lib/field_outbox";
import { recordTiming } from "@/lib/field_timing";

export class FieldError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export async function fx<T>(path: string, init: RequestInit = {}): Promise<T> {
  const isForm = init.body instanceof FormData;
  const res = await apiFetch(`/api/v1${path}`, { ...init, headers: isForm ? init.headers : { "Content-Type": "application/json", ...(init.headers ?? {}) } });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = (body as { detail?: unknown }).detail;
    throw new FieldError(res.status, typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => (x as { msg?: string }).msg).join("; ") : "Request failed.");
  }
  return body as T;
}
export const fpost = <T,>(path: string, data: unknown) => fx<T>(path, { method: "POST", body: data instanceof FormData ? data : JSON.stringify(data) });

/** A fresh idempotency key; keep it until the server answered, so a resend after a dropped connection is not a duplicate. */
export const newRef = () => (typeof crypto !== "undefined" && "randomUUID" in crypto ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2)}`);

// ── offline (owner 2026-12-13) ────────────────────────────────────────────────

let fieldUser = "anon";
/** Whose phone data this is: the saved copies and the queue are kept per user. */
export function setFieldUser(userId?: string | number | null) { fieldUser = userId ? String(userId) : "anon"; setQueueUser(userId); }

/** Try again later? No network, the server down or busy, or a sign-in needed. Any other answer from the server is final. */
export const retryable = (e: unknown) => !(e instanceof FieldError) || e.status >= 500 || [401, 408, 429].includes(e.status);

const CACHE = "povu.field.cache.";
/** GET that keeps the last good answer on this phone; without network it returns that copy and when it was saved. */
export async function fxCached<T>(path: string): Promise<{ data: T; savedAt: string | null }> {
  const key = `${CACHE}${fieldUser}.${path}`;
  try {
    const data = await fx<T>(path);
    try { localStorage.setItem(key, JSON.stringify({ at: new Date().toISOString(), data })); } catch { /* storage full: still online */ }
    return { data, savedAt: null };
  } catch (e) {
    const saved = retryable(e) ? localStorage.getItem(key) : null;
    if (!saved) throw e;
    const { at, data } = JSON.parse(saved) as { at: string; data: T };
    return { data, savedAt: at };
  }
}

/** Sign-out: drop the saved copies (customers, invoices, prices). Unsent work in the queue stays for that user. */
export function clearFieldCache() {
  if (typeof localStorage === "undefined") return;
  for (const k of Object.keys(localStorage)) if (k.startsWith(CACHE)) localStorage.removeItem(k);
}

export const OUTBOX_EVENT = "povu-field-outbox";
const changed = () => { if (typeof window !== "undefined") window.dispatchEvent(new Event(OUTBOX_EVENT)); };

/** Send now, or keep it on the phone when there is no network (or earlier work is still waiting, so the order is kept).
 *  captured_at = now, so the server dates it by when the rep did it. */
export async function sendOrQueue<T>(kind: QueuedKind, path: string, body: Record<string, unknown>, label: string, customerId: string)
  : Promise<{ queued: true } | { queued: false; result: T }> {
  const b = { ...body, captured_at: new Date().toISOString() };
  const item: Queued = { ref: String(body.client_ref), kind, path, body: b, label, customer_id: customerId, at: b.captured_at };
  const offline = typeof navigator !== "undefined" && navigator.onLine === false;
  if (offline || readQueue().length) { enqueue(item); changed(); return { queued: true }; }
  try {
    const t0 = performance.now();
    const result = await fpost<T>(path, b);
    recordTiming(`send_${kind}`, t0);   // P-5: how long a send took on this phone's network
    return { queued: false, result };
  } catch (e) {
    if (!retryable(e)) throw e;
    enqueue(item); changed();
    return { queued: true };
  }
}

/** Send what waits on this phone (front to back); returns how many went and how many the server refused. */
export async function syncQueue() {
  const r = await flushQueue((path, body) => fpost(path, body), retryable);
  if (r.sent || r.rejected) changed();
  return r;
}

/** The receipt code shown to the customer for a collection; same rule as the server (field_app.receipt_code). */
export function receiptCode(clientRef: string) {
  const k = clientRef.replace(/[^A-Za-z0-9]/g, "").toUpperCase().slice(0, 10);
  return `R-${k.slice(0, 5)}-${k.slice(5)}`;
}

/** A GPS fix with its accuracy radius (metres), or why there is none ("denied" = the user/browser blocked location). */
export type Fix = { lat: number; lng: number; accuracy: number; at: number } | { error: "denied" | "unavailable" };   // at = fix time (ms)
export function positionFix(maxAge = 60000): Promise<Fix> {   // maxAge 0 = a new fix, never a cached one
  return new Promise((resolve) => {
    if (typeof navigator === "undefined" || !navigator.geolocation) return resolve({ error: "unavailable" });
    navigator.geolocation.getCurrentPosition(
      (p) => resolve({ lat: +p.coords.latitude.toFixed(7), lng: +p.coords.longitude.toFixed(7), accuracy: Math.round(p.coords.accuracy * 10) / 10, at: p.timestamp }),
      (e) => resolve({ error: e.code === e.PERMISSION_DENIED ? "denied" : "unavailable" }), { enableHighAccuracy: true, timeout: 10000, maximumAge: maxAge });
  });
}

export async function currentPosition(): Promise<{ lat: number; lng: number } | null> {
  const f = await positionFix();
  return "error" in f ? null : { lat: f.lat, lng: f.lng };
}

export interface FieldMe {
  full_name: string; rep: { id: string; code: string; name: string; vehicle_type: string; region: string | null } | null;
  van: { id: string; van_code: string } | null; is_driver: boolean; is_collector: boolean; can_audit: boolean; can_supervise: boolean;
}
export interface CollectorAccount {
  case_id: string; case_no: string; status: string; customer_id: string; name: string; contact: string | null; phone: string | null;
  address: string | null; lat: number | null; lng: number | null; overdue: number; open_balance: number; currency: string; next_action_date: string | null;
}
export interface Stop {
  customer_id: string; name: string; contact: string | null; phone: string | null; address: string | null; route: string; sequence: number;
  lat: number | null; lng: number | null; visit: { id: string; outcome: string; order_id: string | null } | null; open_balance: number; currency: string;
}
export interface Today { date: string; stops: Stop[]; visited: number; sold_today: number; target_amount: number | null }
export interface CatalogItem { product_id: string; sku: string; name: string; uom: string; unit_price: number }
export interface OpenInvoice { id: string; invoice_no: string; due_date: string; currency: string; total: number; outstanding: number; overdue: boolean }
export interface TripStop { id: string; sequence: number; status: string; failure_reason: string | null; shipment_no: string; order_no: string; customer: string; phone: string | null; address: string | null; lat: number | null; lng: number | null }
export interface Trip { id: string; trip_no: string; trip_date: string; status: string; vehicle: string | null; stops: TripStop[] }
export interface AuditRow { id: string; audit_no: string; date: string; outlet: string; rep: string | null; score: number; photos: number; failed: string[] }
export interface ComplianceRow {
  rep_id: string; rep: string; code: string; vehicle: string; route_stops: number; visits: number; outlets_visited: number;
  coverage_pct: number | null; visits_with_gps_pct: number | null; last_visit_at: string | null; orders: number; order_value: number;
  collections: number; collected: number; audits: number; audit_score: number | null;
}
export const kes = (n: number | null | undefined, cur = "KES") => n == null ? "—" : `${cur} ${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
export const mapsLink = (lat: number | null, lng: number | null, address: string | null) =>
  lat != null && lng != null ? `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}` : address ? `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(address)}` : null;

/** While `path` is set, post this phone's position there at most every 30 s (live van map, live delivery tracking for the customer).
 *  Offline or refused: the next fix tries again. */
export function useLiveReport(path: string | null) {
  useEffect(() => {
    if (!path || typeof navigator === "undefined" || !navigator.geolocation) return;
    let last = 0;
    const id = navigator.geolocation.watchPosition((p) => {
      if (Date.now() - last < 30_000) return;
      last = Date.now();
      fpost(path, { lat: +p.coords.latitude.toFixed(7), lng: +p.coords.longitude.toFixed(7) }).catch(() => {});
    }, () => {}, { enableHighAccuracy: true, maximumAge: 30_000 });
    return () => navigator.geolocation.clearWatch(id);
  }, [path]);
}
