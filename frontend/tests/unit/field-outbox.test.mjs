// Field app offline queue (owner 2026-12-13): per user, sent front to back, a retryable failure keeps the rest,
// a refusal moves the item to the rejected list and the next one still goes.
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

const store = new Map();
globalThis.localStorage = { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
const { setQueueUser, enqueue, readQueue, readRejected, dismissRejected, flushQueue, queuedVisitRef } = await import("../../src/lib/field_outbox.ts");

const item = (ref, kind = "visit", customer_id = "duka-safi") =>
  ({ ref, kind, path: `/field/${kind}s`, body: { client_ref: ref }, label: `${kind} ${ref}`, customer_id, at: "2026-12-13T08:00:00Z" });
class Refused extends Error { constructor(status, m) { super(m); this.status = status; } }
const retryable = (e) => !(e instanceof Refused) || e.status >= 500;

beforeEach(() => { store.clear(); setQueueUser("rep-a"); });

test("queue is per user and the same ref is not queued twice", () => {
  enqueue(item("v1"));
  enqueue(item("v1"));
  assert.equal(readQueue().length, 1);
  setQueueUser("rep-b");
  assert.deepEqual(readQueue(), []);
  setQueueUser("rep-a");
  assert.equal(queuedVisitRef("duka-safi"), "v1");
  assert.equal(queuedVisitRef("mama-njeri-kiosk"), null);
  enqueue(item("v2"));   // a second visit to the same shop: an order made now belongs to the latest one
  assert.equal(queuedVisitRef("duka-safi"), "v2");
});

test("sends in the order made; no network stops and keeps the rest", async () => {
  enqueue(item("v1")); enqueue(item("o1", "order")); enqueue(item("c1", "collection"));
  const sent = [];
  let up = 2;
  const r = await flushQueue(async (path, body) => { if (!up--) throw new TypeError("Failed to fetch"); sent.push(body.client_ref); }, retryable);
  assert.deepEqual(sent, ["v1", "o1"]);
  assert.deepEqual(r, { sent: 2, rejected: 0, stopped: true });
  assert.deepEqual(readQueue().map((x) => x.ref), ["c1"]);
  const again = await flushQueue(async (path, body) => { sent.push(body.client_ref); }, retryable);
  assert.deepEqual(again, { sent: 1, rejected: 0, stopped: false });
  assert.equal(store.has("povu.field.outbox.rep-a"), false);   // empty queue: the key is removed
});

test("a refusal is recorded with the server's message and the next item still goes; server down is retried", async () => {
  enqueue(item("o-old", "order")); enqueue(item("v2")); enqueue(item("c2", "collection"));
  const r = await flushQueue(async (path, body) => {
    if (body.client_ref === "o-old") throw new Refused(422, "The delivery date cannot be in the past.");
    if (body.client_ref === "c2") throw new Refused(503, "Service unavailable");
  }, retryable);
  assert.deepEqual(r, { sent: 1, rejected: 1, stopped: true });
  assert.deepEqual(readRejected().map((x) => x.message), ["The delivery date cannot be in the past."]);
  assert.deepEqual(readQueue().map((x) => x.ref), ["c2"]);
  dismissRejected();
  assert.deepEqual(readRejected(), []);
});

test("two flushes at once send each item once", async () => {
  enqueue(item("v3")); enqueue(item("v4"));
  const sent = [];
  const send = async (path, body) => { await new Promise((r) => setTimeout(r, 5)); sent.push(body.client_ref); };
  await Promise.all([flushQueue(send, retryable), flushQueue(send, retryable)]);
  assert.deepEqual(sent, ["v3", "v4"]);
});
