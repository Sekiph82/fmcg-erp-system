// Usage: node frontend/e2e/sw-generic-push-check.mjs [path to sw.js]   (default: frontend/public/sw.js)
// Runs frontend/public/sw.js's push handler with a stub service-worker global: the generic lock-screen text in the phone's language.
import fs from "node:fs";
import vm from "node:vm";
const src = fs.readFileSync(process.argv[2] || new URL("../public/sw.js", import.meta.url), "utf8");
async function shown(languages, payload) {
  const handlers = {}; let note = null; const pending = [];
  const self = { navigator: { languages, language: languages[0] }, location: { origin: "https://erp.test" }, clients: { matchAll: async () => [], openWindow: async () => null },
    addEventListener: (n, f) => { handlers[n] = f; }, skipWaiting: () => Promise.resolve(),
    registration: { showNotification: async (title, opts) => { note = { title, body: opts.body }; } } };
  vm.runInNewContext(src, { self, fetch: async () => ({}), caches: { keys: async () => [], delete: async () => true, open: async () => ({}) }, URL, Promise, console });
  handlers.push({ data: { json: () => structuredClone(payload) }, waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  return note;
}
const generic = { title: "POVU ERP", body: "You have a new notification. Open POVU to read it.", generic: true, url: "/dashboard" };
const cases = [
  [["tr-TR", "en-US"], generic, "Yeni bir bildiriminiz var. Okumak için POVU'yu açın."],
  [["sw-KE"], generic, "Una arifa mpya. Fungua POVU uisome."],
  [["en-GB"], generic, generic.body],
  [["de-DE"], generic, generic.body],
  [["tr-TR"], { title: "Invoice", body: "Preview text the person turned on", url: "/x" }, "Preview text the person turned on"],
];
let bad = 0;
for (const [langs, p, want] of cases) {
  const n = await shown(langs, p); const ok = n && n.body === want; bad += !ok;
  console.log(`${ok ? "PASS" : "FAIL"} ${langs.join(",")} generic=${!!p.generic} -> ${JSON.stringify(n && n.body)}`);
}
console.log(`TOTAL ${cases.length - bad} PASS / ${bad} FAIL`); process.exit(bad ? 1 : 0);
