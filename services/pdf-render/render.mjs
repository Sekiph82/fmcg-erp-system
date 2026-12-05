// M56.S01.T001 pdfme render core (pdfme: MIT, (c) HandDot; Noto Sans: SIL OFL-1.1). Templates are data only (JSON), never code.
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { checkTemplate } from "@pdfme/common";
import { generate } from "@pdfme/generator";
import { text, multiVariableText, table, image, line, rectangle, barcodes } from "@pdfme/schemas";

const require = createRequire(import.meta.url);
const font = (p) => readFileSync(require.resolve(`@expo-google-fonts/noto-sans/${p}`));
export const FONTS = {
  NotoSans: { data: font("400Regular/NotoSans_400Regular.ttf"), fallback: true },
  NotoSansBold: { data: font("700Bold/NotoSans_700Bold.ttf") },
};
// only these plugins: no remote image fetch, no signature/form widgets
export const PLUGINS = { text, multiVariableText, table, image, line, rectangle, qrcode: barcodes.qrcode, code128: barcodes.code128,
  ean13: barcodes.ean13, gs1datamatrix: barcodes.gs1datamatrix };

export class BadTemplate extends Error {}

export function validate(template) {
  try { checkTemplate(template); } catch (e) { throw new BadTemplate(String(e.message || e).slice(0, 300)); }
  if (typeof template.basePdf === "string") throw new BadTemplate("basePdf must be a page size object, not a PDF file or URL");
  for (const page of template.schemas) for (const s of page) {
    if (!(s.type in PLUGINS)) throw new BadTemplate(`field type "${s.type}" is not allowed`);
    if (s.type === "image" && s.content && !String(s.content).startsWith("data:image/")) throw new BadTemplate("images must be data URLs");
  }
}

// a stored template may list only the fields it changes: each schema starts from its plugin's own defaults
export const withDefaults = (template) => ({ ...template, schemas: template.schemas.map((page) => page.map((s) => ({ ...(PLUGINS[s.type]?.propPanel?.defaultSchema || {}), ...s }))) });

export async function render(template, inputs) {
  validate(template);
  template = withDefaults(template);
  if (!Array.isArray(inputs) || inputs.length === 0 || inputs.length > 50) throw new BadTemplate("inputs must be a list of 1 to 50 records");
  for (const rec of inputs) for (const v of Object.values(rec)) if (typeof v !== "string") throw new BadTemplate("every input value must be a string");
  const imageFields = new Set(template.schemas.flat().filter((s) => s.type === "image").map((s) => s.name));
  for (const rec of inputs) for (const [k, v] of Object.entries(rec)) if (imageFields.has(k) && v && !v.startsWith("data:image/")) throw new BadTemplate("images must be data URLs");
  const pdf = await generate({ template, inputs, plugins: PLUGINS, options: { font: FONTS, title: "POVU document" } });
  return Buffer.from(pdf);
}
