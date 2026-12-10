// Decode the generated label PNGs with zxing-wasm: the same decoder the iPhone camera fallback (barcode-detector
// ponyfill) runs in the browser. Usage: node decode_labels.mjs <frontend dir>
import { readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const req = createRequire(join(process.argv[2], "package.json"));
const { readBarcodes } = await import(pathToFileURL(req.resolve("zxing-wasm/reader")).href);
const GS = String.fromCharCode(0x1d);
const show = (v) => (v == null ? null : v.split(GS).join("<GS>"));
const expected = JSON.parse(readFileSync(join(here, "expected.json"), "utf8"));
const rows = [];
let bad = 0;
for (const [file, modes] of Object.entries(expected)) for (const [textMode, want] of Object.entries(modes)) {
  const [hit] = await readBarcodes(new Uint8Array(readFileSync(join(here, file))), { tryHarder: true, textMode });
  const got = hit?.text ?? null;
  const ok = got === want;
  if (!ok) bad++;
  rows.push({ file, textMode, format: hit?.format ?? null, symbologyIdentifier: hit?.symbologyIdentifier ?? null,
              decoded: show(got), expected: show(want), ok });
}
writeFileSync(join(here, "decode_results.json"), JSON.stringify(rows, null, 1));
console.table(rows);
process.exit(bad ? 1 : 0);
