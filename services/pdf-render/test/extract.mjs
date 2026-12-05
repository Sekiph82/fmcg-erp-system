// dev helper for the backend DB test: node test/extract.mjs <file.pdf> -> {"pages": n, "texts": [...], "qr": "<last page QR or null>"}
import { readFileSync } from "node:fs";
import { open, pageTexts, qrOnPage } from "./pdftools.mjs";
const doc = await open(readFileSync(process.argv[2]));
console.log(JSON.stringify({ pages: doc.numPages, texts: await pageTexts(doc), qr: await qrOnPage(doc, doc.numPages, 4) }));
