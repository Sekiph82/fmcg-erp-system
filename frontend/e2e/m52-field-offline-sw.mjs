// The Swahili language file is loaded on demand (scripts/i18n-split.mjs): a rep whose phone is set to Kiswahili opens the field
// page once with network, loses it, reloads, and must still see the screens in Kiswahili (the service worker kept the file).
// Synthetic POVU data only, against the local walk stack (never the dev stack).
//   E2E_BASE_URL=http://localhost:3252 M52_PERSONA_PASSWORD=... node e2e/m52-field-offline-sw.mjs <screenshot.jpg>
import { chromium } from "playwright";

const B = (process.env.E2E_BASE_URL || "http://localhost:3252").replace(/\/$/, "");
const b = await chromium.launch();
const ctx = await b.newContext({ viewport: { width: 390, height: 844 }, isMobile: true, serviceWorkers: "allow", permissions: ["geolocation"], geolocation: { latitude: -1.28, longitude: 36.81 } });
await ctx.addInitScript(() => localStorage.setItem("povu.lang", "sw"));
const p = await ctx.newPage();
await p.goto(`${B}/login`, { waitUntil: "networkidle" });
await p.getByTestId("login-username").fill("m52_field_rep_foot"); await p.getByTestId("login-password").fill(process.env.M52_PERSONA_PASSWORD || "");
await p.getByTestId("login-submit").click(); await p.waitForURL(/\/dashboard/, { timeout: 60000 });
await p.goto(`${B}/dashboard/field`, { waitUntil: "networkidle" }); await p.evaluate(() => navigator.serviceWorker?.ready); await p.waitForTimeout(5000);
const on = await p.evaluate(() => document.body.innerText.includes("POVU Demo Customer Buyer"));
await ctx.setOffline(true); await p.reload({ waitUntil: "load" }).catch(() => {}); await p.waitForTimeout(6000);
await p.getByRole("button", { name: /POVU Demo Customer Buyer/ }).click();
const tab = await p.getByRole("tab", { name: "Agizo", exact: true }).count();     // "Order" in Kiswahili
const eng = await p.getByRole("tab", { name: "Order", exact: true }).count();
console.log(JSON.stringify({ online_route: on, offline_sw_tab_Agizo: tab, offline_english_tab_Order: eng }));
await p.screenshot({ path: process.argv[2] || "field-offline-sw.jpg", type: "jpeg", quality: 50 });
await b.close();
const ok = tab === 1 && eng === 0 && on; console.log(ok ? "PASS" : "FAIL"); process.exit(ok ? 0 : 1);
