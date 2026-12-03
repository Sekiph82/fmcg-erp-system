import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Served by the CONNECT proxy at "/" (connect/proxy/Caddyfile); Matrix and Element live on the same origin.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", target: "es2022", chunkSizeWarningLimit: 4000 },
  server: { port: 5178, proxy: { "/_matrix": "http://localhost:8448", "/povu-brand": "http://localhost:8448", "/manifest.json": "http://localhost:8448" } },
});
