// test helper: node test/topng.mjs in.pdf out.png [scale]  (page 1 rasterised, dev only)
import { readFileSync, writeFileSync } from "node:fs";
import { open, pagePng } from "./pdftools.mjs";
const [, , src, dst, scale] = process.argv;
writeFileSync(dst, await pagePng(await open(readFileSync(src)), 1, Number(scale || 2)));
