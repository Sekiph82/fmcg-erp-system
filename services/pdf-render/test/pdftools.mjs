// test helpers: read text per page and decode QR codes from a rendered page (pdfjs-dist + @napi-rs/canvas + jsQR, dev only)
import { createHash } from "node:crypto";
import jsQR from "jsqr";
import { createCanvas } from "@napi-rs/canvas";
import * as pdfjs from "pdfjs-dist/legacy/build/pdf.mjs";

export async function open(buf) { return pdfjs.getDocument({ data: new Uint8Array(buf), verbosity: 0 }).promise; }
export async function pageTexts(doc) {
  const out = [];
  for (let i = 1; i <= doc.numPages; i++) out.push((await (await doc.getPage(i)).getTextContent()).items.map((t) => t.str).join(" "));
  return out;
}
export const sha = (s) => createHash("sha256").update(s).digest("hex").slice(0, 16);
export async function qrOnPage(doc, n, scale = 3) {
  const page = await doc.getPage(n); const vp = page.getViewport({ scale });
  const canvas = createCanvas(Math.ceil(vp.width), Math.ceil(vp.height)); const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  await page.render({ canvasContext: ctx, viewport: vp }).promise;
  const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
  return jsQR(new Uint8ClampedArray(img.data), img.width, img.height)?.data ?? null;
}
export async function pagePng(doc, n, scale = 2) {
  const page = await doc.getPage(n); const vp = page.getViewport({ scale });
  const canvas = createCanvas(Math.ceil(vp.width), Math.ceil(vp.height)); const ctx = canvas.getContext("2d");
  ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
  await page.render({ canvasContext: ctx, viewport: vp }).promise;
  return canvas.toBuffer("image/png");
}
