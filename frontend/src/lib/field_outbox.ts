// Field app offline queue (owner 2026-12-13): visits, orders and collections made without network wait on this phone
// (localStorage, per user) and are sent in the order they were made once the network is back. Each carries its client_ref,
// so a resend is never a second record, and captured_at, so the server dates it by when the rep did it.
// No imports, so it can be unit-tested (tests/unit/field-outbox.test.mjs).
export type QueuedKind = "visit" | "order" | "collection";
export interface Queued { ref: string; kind: QueuedKind; path: string; body: Record<string, unknown>; label: string; customer_id: string; at: string }
export interface Rejected { label: string; message: string; at: string }

let queueUser = "anon";
export function setQueueUser(userId?: string | number | null) { queueUser = userId ? String(userId) : "anon"; }
const qKey = () => `povu.field.outbox.${queueUser}`;
const rKey = () => `povu.field.rejected.${queueUser}`;

function read<T>(key: string): T[] {
  try { const v = JSON.parse(localStorage.getItem(key) ?? "[]"); return Array.isArray(v) ? v : []; } catch { return []; }
}
function write<T>(key: string, rows: T[]) {
  if (rows.length) localStorage.setItem(key, JSON.stringify(rows)); else localStorage.removeItem(key);
}

export const readQueue = () => read<Queued>(qKey());
export const readRejected = () => read<Rejected>(rKey());
export function dismissRejected() { localStorage.removeItem(rKey()); }

/** Add to the end of the queue (a second add of the same ref is ignored). */
export function enqueue(item: Queued) {
  const q = readQueue();
  if (!q.some((x) => x.ref === item.ref)) write(qKey(), [...q, item]);
}

/** The queued visit for this customer, if any (an order made after it names it by its ref). */
export const queuedVisitRef = (customerId: string) => [...readQueue()].reverse().find((x) => x.kind === "visit" && x.customer_id === customerId)?.ref ?? null;   // the latest visit

let running: Promise<{ sent: number; rejected: number; stopped: boolean }> | null = null;

/** Send the queue front to back. A retryable failure (no network, server down, sign-in needed) stops and keeps the rest;
 *  a final answer (4xx) drops that item into the rejected list with the server's message, and the next one goes on. */
export function flushQueue(send: (path: string, body: Record<string, unknown>) => Promise<unknown>, retryable: (e: unknown) => boolean)
  : Promise<{ sent: number; rejected: number; stopped: boolean }> {
  if (running) return running;
  running = (async () => {
    let sent = 0, rejected = 0, stopped = false;
    for (const item of readQueue()) {
      try {
        await send(item.path, item.body);
        sent++;
      } catch (e) {
        if (retryable(e)) { stopped = true; break; }
        rejected++;
        write(rKey(), [...readRejected(), { label: item.label, message: (e as Error)?.message || "Refused", at: item.at }]);
      }
      write(qKey(), readQueue().filter((x) => x.ref !== item.ref));
    }
    return { sent, rejected, stopped };
  })().finally(() => { running = null; });
  return running;
}
