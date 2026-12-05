import { test } from "node:test";
import assert from "node:assert/strict";
process.env.INTERNAL_SERVICE_TOKEN = "svc-token-povu-test";
const { server } = await import("../server.mjs");
const tpl = { basePdf: { width: 80, height: 60, padding: [4, 4, 4, 4] }, schemas: [[{ name: "a", type: "text", position: { x: 4, y: 4 }, width: 60, height: 8 }]] };

test("token required, render and validate work, bad template is 422", async () => {
  await new Promise((r) => server.listen(0, "127.0.0.1", r));
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    const post = (path, body, token) => fetch(base + path, { method: "POST", headers: { "content-type": "application/json", ...(token ? { "x-internal-token": token } : {}) }, body: JSON.stringify(body) });
    assert.equal((await post("/render", { template: tpl, inputs: [{ a: "POVU" }] })).status, 401);
    assert.equal((await post("/render", { template: tpl, inputs: [{ a: "POVU" }] }, "wrong")).status, 401);
    const ok = await post("/render", { template: tpl, inputs: [{ a: "POVU" }] }, "svc-token-povu-test");
    assert.equal(ok.status, 200); assert.equal(ok.headers.get("content-type"), "application/pdf");
    assert.equal(Buffer.from(await ok.arrayBuffer()).subarray(0, 5).toString(), "%PDF-");
    assert.equal((await post("/validate", { template: tpl }, "svc-token-povu-test")).status, 200);
    assert.equal((await post("/validate", { template: { ...tpl, schemas: "x" } }, "svc-token-povu-test")).status, 422);
    assert.equal((await fetch(base + "/health")).status, 200);
  } finally { server.close(); }
});
