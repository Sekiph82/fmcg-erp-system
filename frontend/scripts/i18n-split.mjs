// Splits the tx() catalogs (staff_ui.json, backend_messages.json: {"en","sw","tr"} in one file, about 4 MB) into one file per
// non-English locale under src/lib/i18n/messages/split/, so a phone downloads only its own language (English needs none: its
// values equal the keys). Run by next.config.mjs before every dev/build/start, so the split files never lag the sources;
// `node scripts/i18n-split.mjs` does the same by hand. The split folder is generated, not committed.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const SRC = path.join(ROOT, "src", "lib", "i18n", "messages");
const OUT = path.join(SRC, "split");
export const SPLIT_SOURCES = ["staff_ui", "backend_messages"];
export const SPLIT_LOCALES = ["sw", "tr"];

/** writes split/<name>.<locale>.json when missing or older than its source; returns the files written */
export function splitCatalogs() {
  fs.mkdirSync(OUT, { recursive: true });
  const written = [];
  for (const name of SPLIT_SOURCES) {
    const src = path.join(SRC, `${name}.json`); const srcTime = fs.statSync(src).mtimeMs;
    const outs = SPLIT_LOCALES.map((l) => path.join(OUT, `${name}.${l}.json`));
    if (outs.every((f) => fs.existsSync(f) && fs.statSync(f).mtimeMs >= srcTime)) continue;
    const all = JSON.parse(fs.readFileSync(src, "utf8"));
    for (const [i, l] of SPLIT_LOCALES.entries()) {
      if (!all[l]) throw new Error(`${name}.json has no "${l}" catalog`);
      fs.writeFileSync(outs[i], JSON.stringify(all[l])); written.push(path.relative(ROOT, outs[i]));
    }
  }
  return written;
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const w = splitCatalogs();
  console.log(w.length ? `i18n split: wrote ${w.join(", ")}` : "i18n split: up to date");
}
