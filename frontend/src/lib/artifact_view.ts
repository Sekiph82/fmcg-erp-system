// M60 INT-127: which engineering files may be shown in the ERP page, and the SVG passivity check (pure; unit-tested).
export type ViewMode = "image" | "pdf" | "model" | "download";

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/svg+xml"];

// M60 INT-R024: the page holds a viewed file whole in memory (blob, and a 3D model again in the GPU), so above these sizes a file is
// download-only; an unknown size is not opened blindly. The upload limit itself stays ECOSYSTEM_ARTIFACT_MAX_BYTES (1 GB).
const MB = 1024 * 1024;
export const VIEW_MAX_BYTES: Record<Exclude<ViewMode, "download">, number> = { image: 25 * MB, pdf: 50 * MB, model: 50 * MB };
export function tooLargeToView(mode: ViewMode, byteSize: number | null | undefined): boolean {
  if (mode === "download") return false;
  return typeof byteSize !== "number" || byteSize > VIEW_MAX_BYTES[mode];
}

export function viewMode(mediaType: string | undefined): ViewMode {
  if (mediaType && IMAGE_TYPES.includes(mediaType)) return "image";
  if (mediaType === "application/pdf") return "pdf";
  if (mediaType === "model/gltf-binary") return "model";
  return "download";
}

// Defense in depth on top of the server-side upload check: an SVG with script, event handlers, foreign content or external refs is not shown.
const ACTIVE_SVG = /<\s*(script|foreignObject|iframe|embed|object)\b|\son[a-z]+\s*=|(?:href|src)\s*=\s*["']\s*(?:https?:|\/\/|javascript:|data:text)|@import|url\(\s*["']?\s*(?:https?:|\/\/)/i;
export const svgIsPassive = (text: string) => !ACTIVE_SVG.test(text);

// GLB (binary glTF 2.0) is shown in a 3D viewer only when nothing in it makes the viewer fetch from outside or run a decoder from a CDN:
// no Draco / Meshopt / KTX2 compression (their decoders load from a third-party host by default) and no external buffer or image URI.
export type GlbCheck = { ok: true } | { ok: false; reason: "not_glb" | "compressed" | "external" };
const COMPRESSED = ["KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_meshopt_compression", "KHR_texture_basisu"];

export function glbCheck(buf: ArrayBuffer): GlbCheck {
  if (buf.byteLength < 20) return { ok: false, reason: "not_glb" };
  const v = new DataView(buf);
  if (v.getUint32(0, true) !== 0x46546c67 || v.getUint32(4, true) !== 2 || v.getUint32(8, true) !== buf.byteLength) return { ok: false, reason: "not_glb" };
  const len = v.getUint32(12, true);
  if (v.getUint32(16, true) !== 0x4e4f534a || len > 4_000_000 || 20 + len > buf.byteLength) return { ok: false, reason: "not_glb" };   // first chunk must be JSON
  let json: { extensionsUsed?: string[]; extensionsRequired?: string[]; buffers?: { uri?: string }[]; images?: { uri?: string }[] };
  try { json = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 20, len))); } catch { return { ok: false, reason: "not_glb" }; }
  if ([...(json.extensionsUsed ?? []), ...(json.extensionsRequired ?? [])].some((e) => COMPRESSED.includes(e))) return { ok: false, reason: "compressed" };
  if ([...(json.buffers ?? []), ...(json.images ?? [])].some((x) => typeof x.uri === "string" && !x.uri.startsWith("data:"))) return { ok: false, reason: "external" };
  return { ok: true };
}
