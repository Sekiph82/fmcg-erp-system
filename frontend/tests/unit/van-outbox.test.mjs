// M52 LG-4: the offline outbox is keyed per user AND van, so two drivers sharing one device never see or send each other's queued sales.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const { setOutboxUser, readOutbox, writeOutbox } = await import("../../src/lib/van_outbox.ts");
const sale = (id) => ({ offline_id: id, lines: [{ sku: "POVU-DISH-750", qty: 12 }] });
const EMPTY = { transactions: [], payments: [] };

beforeEach(() => store.clear());

test("two users on one device and one van keep separate queues", () => {
  setOutboxUser("driver-a");
  writeOutbox("van-1", { transactions: [sale("a1")], payments: [] });
  setOutboxUser("driver-b");
  assert.deepEqual(readOutbox("van-1"), EMPTY);                       // B does not see A's queued sale
  writeOutbox("van-1", { transactions: [sale("b1")], payments: [{ offline_id: "bp1", amount: 100 }] });
  setOutboxUser("driver-a");
  assert.deepEqual(readOutbox("van-1").transactions.map((t) => t.offline_id), ["a1"]);   // A's queue is untouched by B
  setOutboxUser("driver-b");
  assert.deepEqual(readOutbox("van-1").transactions.map((t) => t.offline_id), ["b1"]);
});

test("one user's vans are separate, and syncing one queue leaves the others", () => {
  setOutboxUser(7);
  writeOutbox("van-1", { transactions: [sale("x")], payments: [] });
  writeOutbox("van-2", { transactions: [sale("y")], payments: [] });
  writeOutbox("van-1", EMPTY);                                        // synced: the key is removed, not left as an empty record
  assert.deepEqual(readOutbox("van-1"), EMPTY);
  assert.deepEqual(readOutbox("van-2").transactions.map((t) => t.offline_id), ["y"]);
  assert.deepEqual([...store.keys()], ["povu.van.outbox.7.van-2"]);
});

test("signed out falls back to a shared 'anon' queue and damaged storage reads as empty", () => {
  setOutboxUser(null);
  writeOutbox("van-1", { transactions: [sale("z")], payments: [] });
  assert.ok(store.has("povu.van.outbox.anon.van-1"));
  setOutboxUser("driver-a");
  assert.deepEqual(readOutbox("van-1"), EMPTY);                       // a signed-in user never inherits the anonymous queue
  store.set("povu.van.outbox.driver-a.van-1", "{not json");
  assert.deepEqual(readOutbox("van-1"), EMPTY);
});
