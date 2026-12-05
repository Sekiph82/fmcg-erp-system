// M56.S01.T001 internal PDF render sidecar: POST /render {template, inputs} -> application/pdf. Internal network only; every call
// needs X-Internal-Token = INTERNAL_SERVICE_TOKEN (the ERP calls it through core/provider_http.internal_client()).
import { createServer } from "node:http";
import { timingSafeEqual, createHash } from "node:crypto";
import { render, validate, BadTemplate } from "./render.mjs";

const TOKEN = process.env.INTERNAL_SERVICE_TOKEN || "";
const HOST = process.env.HOST || "127.0.0.1", PORT = Number(process.env.PORT || 3000), MAX = 2 * 1024 * 1024;
if (!TOKEN) { console.error("INTERNAL_SERVICE_TOKEN is not set; refusing to start"); process.exit(1); }
const digest = (s) => createHash("sha256").update(String(s)).digest();
const authed = (req) => timingSafeEqual(digest(req.headers["x-internal-token"] || ""), digest(TOKEN));
const send = (res, code, obj) => { res.writeHead(code, { "content-type": "application/json" }); res.end(JSON.stringify(obj)); };

export const server = createServer(async (req, res) => {
  if (req.method === "GET" && req.url === "/health") return send(res, 200, { ok: true });
  if (!authed(req)) return send(res, 401, { detail: "service token required" });
  if (req.method !== "POST" || !["/render", "/validate"].includes(req.url)) return send(res, 404, { detail: "not found" });
  let size = 0; const parts = [];
  for await (const c of req) { size += c.length; if (size > MAX) return send(res, 413, { detail: "body too large" }); parts.push(c); }
  let body;
  try { body = JSON.parse(Buffer.concat(parts).toString("utf8")); } catch { return send(res, 400, { detail: "invalid JSON" }); }
  try {
    if (req.url === "/validate") { validate(body.template); return send(res, 200, { ok: true }); }
    const pdf = await render(body.template, body.inputs);
    res.writeHead(200, { "content-type": "application/pdf", "content-length": pdf.length }); res.end(pdf);
  } catch (e) {
    if (e instanceof BadTemplate) return send(res, 422, { detail: e.message });
    console.error("render failed:", String(e.message || e).slice(0, 300));
    return send(res, 500, { detail: "render failed" });
  }
});

if (process.argv[1]?.endsWith("server.mjs")) server.listen(PORT, HOST, () => console.log(`pdf-render on ${HOST}:${PORT}`));
