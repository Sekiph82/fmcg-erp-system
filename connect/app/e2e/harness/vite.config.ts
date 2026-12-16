// Dev server of the browser-check harness. HARNESS_BACKEND = the ERP under test (a disposable database); HARNESS_PUBLIC = a folder served at "/" (holds
// maps/kenya.pmtiles for the base-map check). Everything stays on localhost.
import path from "node:path";
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const stub = path.resolve(__dirname, "matrix-stub.ts");
const useStub = (): Plugin => ({
  name: "harness-matrix-stub", enforce: "pre",
  resolveId(source, importer) { return importer && /(^|\/)matrix$/.test(source) && !importer.includes("node_modules") ? stub : null; },
});

export default defineConfig({
  root: __dirname,
  plugins: [useStub(), react()],
  publicDir: process.env.HARNESS_PUBLIC || false,
  server: {
    host: "127.0.0.1", port: Number(process.env.HARNESS_PORT || 5189), strictPort: true, fs: { allow: [path.resolve(__dirname, "../..")] },
    proxy: { "/erp-api": { target: process.env.HARNESS_BACKEND || "http://127.0.0.1:8271", rewrite: (p) => p.replace(/^\/erp-api/, "") } },
  },
});
