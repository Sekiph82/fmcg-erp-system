// Offline outbox of the van-sales POS (browser localStorage). No imports, so it can be unit-tested (tests/unit/van-outbox.test.mjs).
export interface Outbox { transactions: Record<string, unknown>[]; payments: Record<string, unknown>[] }
// M52 LG-4: keyed per user AND van, so two drivers sharing a device never see or send each other's queued sales.
let outboxUser = "anon";
export function setOutboxUser(userId?: string | number | null) { outboxUser = userId ? String(userId) : "anon"; }
const outboxKey = (vanId: string) => `povu.van.outbox.${outboxUser}.${vanId}`;
export function readOutbox(vanId: string): Outbox {
  try { return JSON.parse(localStorage.getItem(outboxKey(vanId)) ?? "") as Outbox; } catch { return { transactions: [], payments: [] }; }
}
export function writeOutbox(vanId: string, ob: Outbox) {
  if (ob.transactions.length || ob.payments.length) localStorage.setItem(outboxKey(vanId), JSON.stringify(ob));
  else localStorage.removeItem(outboxKey(vanId));
}
