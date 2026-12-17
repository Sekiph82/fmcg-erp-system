// M60 INT-127: which engineering files may be shown in the ERP page, and the SVG passivity check (pure; unit-tested).
export type ViewMode = "image" | "pdf" | "model" | "mesh" | "download";

const IMAGE_TYPES = ["image/png", "image/jpeg", "image/svg+xml"];
// M60 INT-R024: STL and OBJ (PackLab 3D part files) are parsed here and shown as a generated GLB; STEP and DXF stay download-only.
const MESH_TYPES = ["model/stl", "model/x.stl-binary", "model/x.stl-ascii", "application/sla", "application/vnd.ms-pki.stl", "model/obj"];

// M60 INT-R024: the page holds a viewed file whole in memory (blob, and a 3D model again in the GPU), so above these sizes a file is
// download-only; an unknown size is not opened blindly. The upload limit itself stays ECOSYSTEM_ARTIFACT_MAX_BYTES (1 GB).
const MB = 1024 * 1024;
export const VIEW_MAX_BYTES: Record<Exclude<ViewMode, "download">, number> = { image: 25 * MB, pdf: 50 * MB, model: 50 * MB, mesh: 50 * MB };
export function tooLargeToView(mode: ViewMode, byteSize: number | null | undefined): boolean {
  if (mode === "download") return false;
  return typeof byteSize !== "number" || byteSize > VIEW_MAX_BYTES[mode];
}

export function viewMode(mediaType: string | undefined): ViewMode {
  if (mediaType && IMAGE_TYPES.includes(mediaType)) return "image";
  if (mediaType === "application/pdf") return "pdf";
  if (mediaType === "model/gltf-binary") return "model";
  if (mediaType && MESH_TYPES.includes(mediaType)) return "mesh";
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

// M60 INT-R024: STL (binary or ASCII) and OBJ preview. The file is parsed here, checked, and turned into a minimal GLB (positions +
// flat normals, one grey material) that the existing <model-viewer> shows; nothing in the file is ever handed to a loader. Limits:
// at most MESH_MAX_TRIANGLES triangles, every coordinate finite, a binary STL's triangle count must match its size exactly, an OBJ
// face index must point at an existing vertex. OBJ material/texture references (mtllib, usemtl, vt, vn) are ignored, so no outside
// file is ever fetched.
export const MESH_MAX_TRIANGLES = 1_000_000;
export type MeshResult = { ok: true; glb: ArrayBuffer; triangles: number } | { ok: false; reason: "not_mesh" | "too_large" | "bad_geometry" };

export function meshToGlb(kind: "stl" | "obj", buf: ArrayBuffer): MeshResult {
  const pos = kind === "stl" ? stlPositions(buf) : objPositions(buf);
  if (!(pos instanceof Float32Array)) return { ok: false, reason: pos };
  return { ok: true, glb: positionsToGlb(pos), triangles: pos.length / 9 };
}

export const meshKind = (mediaType: string | undefined): "stl" | "obj" => (mediaType === "model/obj" ? "obj" : "stl");

type Fail = "not_mesh" | "too_large" | "bad_geometry";

function stlPositions(buf: ArrayBuffer): Float32Array | Fail {
  if (buf.byteLength >= 84) {
    const v = new DataView(buf);
    const n = v.getUint32(80, true);
    if (84 + 50 * n === buf.byteLength) {             // binary STL: the size must match the declared count exactly
      if (n === 0) return "bad_geometry";
      if (n > MESH_MAX_TRIANGLES) return "too_large";
      const out = new Float32Array(n * 9);
      for (let t = 0; t < n; t++) {
        for (let k = 0; k < 9; k++) {
          const x = v.getFloat32(84 + t * 50 + 12 + k * 4, true);
          if (!Number.isFinite(x)) return "bad_geometry";
          out[t * 9 + k] = x;
        }
      }
      return out;
    }
  }
  const text = new TextDecoder().decode(buf);
  if (!/^\s*solid\b/i.test(text)) return "not_mesh";
  const nums: number[] = [];
  const re = /vertex\s+(\S+)\s+(\S+)\s+(\S+)/gi;
  for (let m = re.exec(text); m; m = re.exec(text)) {
    if (nums.length >= MESH_MAX_TRIANGLES * 9) return "too_large";
    for (let k = 1; k <= 3; k++) {
      const x = Number(m[k]);
      if (!Number.isFinite(x)) return "bad_geometry";
      nums.push(x);
    }
  }
  if (nums.length === 0 || nums.length % 9 !== 0) return "bad_geometry";
  return Float32Array.from(nums);
}

function objPositions(buf: ArrayBuffer): Float32Array | Fail {
  const verts: number[] = [];
  const tris: number[] = [];
  let faces = 0;
  for (const raw of new TextDecoder().decode(buf).split(/\r?\n/)) {
    const line = raw.trim();
    if (line.startsWith("v ")) {
      const p = line.split(/\s+/).slice(1, 4).map(Number);
      if (p.length !== 3 || !p.every(Number.isFinite)) return "bad_geometry";
      verts.push(...p);
    } else if (line.startsWith("f ")) {
      const nv = verts.length / 3;
      const idx = line.split(/\s+/).slice(1).map((tok) => {
        const i = Number.parseInt(tok.split("/")[0], 10);
        return i < 0 ? nv + i : i - 1;                 // OBJ indices are 1-based; negative ones count back from the last vertex
      });
      if (idx.length < 3 || idx.some((i) => !Number.isInteger(i) || i < 0 || i >= nv)) return "bad_geometry";
      for (let k = 1; k + 1 < idx.length; k++) {      // polygon -> triangle fan
        if (++faces > MESH_MAX_TRIANGLES) return "too_large";
        for (const i of [idx[0], idx[k], idx[k + 1]]) tris.push(verts[i * 3], verts[i * 3 + 1], verts[i * 3 + 2]);
      }
    }
  }
  if (verts.length === 0) return "not_mesh";
  if (tris.length === 0) return "bad_geometry";
  return Float32Array.from(tris);
}

function positionsToGlb(pos: Float32Array): ArrayBuffer {
  const count = pos.length / 3;
  const nrm = new Float32Array(pos.length);
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  for (let t = 0; t < pos.length; t += 9) {
    const ax = pos[t + 3] - pos[t], ay = pos[t + 4] - pos[t + 1], az = pos[t + 5] - pos[t + 2];
    const bx = pos[t + 6] - pos[t], by = pos[t + 7] - pos[t + 1], bz = pos[t + 8] - pos[t + 2];
    let nx = ay * bz - az * by, ny = az * bx - ax * bz, nz = ax * by - ay * bx;
    const len = Math.hypot(nx, ny, nz);
    if (len > 0 && Number.isFinite(len)) { nx /= len; ny /= len; nz /= len; } else { nx = 0; ny = 0; nz = 1; }
    for (let k = 0; k < 3; k++) {
      nrm[t + k * 3] = nx; nrm[t + k * 3 + 1] = ny; nrm[t + k * 3 + 2] = nz;
      for (let a = 0; a < 3; a++) { const x = pos[t + k * 3 + a]; if (x < min[a]) min[a] = x; if (x > max[a]) max[a] = x; }
    }
  }
  const half = pos.byteLength;
  const json = {
    asset: { version: "2.0", generator: "POVU ERP mesh preview" }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0, NORMAL: 1 }, mode: 4, material: 0 }] }],
    materials: [{ pbrMetallicRoughness: { baseColorFactor: [0.72, 0.74, 0.78, 1], metallicFactor: 0.1, roughnessFactor: 0.8 }, doubleSided: true }],
    buffers: [{ byteLength: 2 * half }],
    bufferViews: [{ buffer: 0, byteOffset: 0, byteLength: half, target: 34962 }, { buffer: 0, byteOffset: half, byteLength: half, target: 34962 }],
    accessors: [{ bufferView: 0, componentType: 5126, count, type: "VEC3", min, max }, { bufferView: 1, componentType: 5126, count, type: "VEC3" }],
  };
  let jsonBytes = new TextEncoder().encode(JSON.stringify(json));
  const pad = (4 - (jsonBytes.length % 4)) % 4;
  if (pad) { const p = new Uint8Array(jsonBytes.length + pad).fill(0x20); p.set(jsonBytes); jsonBytes = p; }
  const total = 12 + 8 + jsonBytes.length + 8 + 2 * half;
  const out = new ArrayBuffer(total);
  const v = new DataView(out);
  v.setUint32(0, 0x46546c67, true); v.setUint32(4, 2, true); v.setUint32(8, total, true);
  v.setUint32(12, jsonBytes.length, true); v.setUint32(16, 0x4e4f534a, true);
  new Uint8Array(out, 20, jsonBytes.length).set(jsonBytes);
  const bin = 20 + jsonBytes.length;
  v.setUint32(bin, 2 * half, true); v.setUint32(bin + 4, 0x004e4942, true);
  new Uint8Array(out, bin + 8, half).set(new Uint8Array(pos.buffer, pos.byteOffset, half));
  new Uint8Array(out, bin + 8 + half, half).set(new Uint8Array(nrm.buffer));
  return out;
}
