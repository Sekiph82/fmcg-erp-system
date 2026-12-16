// M60 INT-127: PackLab files are shown only when safe: PNG/JPEG/SVG as images, PDF in the browser viewer, the rest download-only.
import assert from "node:assert/strict";
import { test } from "node:test";

const { viewMode, svgIsPassive } = await import("../../src/lib/artifact_view.ts");

test("view modes by media type", () => {
  for (const t of ["image/png", "image/jpeg", "image/svg+xml"]) assert.equal(viewMode(t), "image");
  assert.equal(viewMode("application/pdf"), "pdf");
  for (const t of ["model/step", "image/vnd.dxf", "model/stl", "model/obj", "application/json", "text/html", undefined]) assert.equal(viewMode(t), "download");
});

test("passive SVG is accepted, active SVG refused", () => {
  assert.equal(svgIsPassive('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v10z" fill="#c00"/></svg>'), true);
  for (const bad of [
    "<svg><script>alert(1)</script></svg>",
    '<svg onload="alert(1)"></svg>',
    '<svg><foreignObject><div/></foreignObject></svg>',
    '<svg><image href="https://evil.example/x.png"/></svg>',
    '<svg><image xlink:href="//evil.example/x.png"/></svg>',
    '<svg><style>@import url(https://evil.example/a.css);</style></svg>',
    '<svg><rect style="fill:url(https://evil.example/p)"/></svg>',
    '<svg><a href="javascript:alert(1)"><rect/></a></svg>',
  ]) assert.equal(svgIsPassive(bad), false, bad);
});

// GLB 3D view (model-viewer): shown only for a well-formed GLB with no compressed or external parts.
const { glbCheck } = await import("../../src/lib/artifact_view.ts");

function glb(json, { version = 2, lie = 0 } = {}) {
  let text = JSON.stringify(json);
  while (text.length % 4) text += " ";
  const body = new TextEncoder().encode(text);
  const buf = new ArrayBuffer(20 + body.length);
  const v = new DataView(buf);
  v.setUint32(0, 0x46546c67, true); v.setUint32(4, version, true); v.setUint32(8, buf.byteLength + lie, true);
  v.setUint32(12, body.length, true); v.setUint32(16, 0x4e4f534a, true);
  new Uint8Array(buf, 20).set(body);
  return buf;
}

test("GLB view mode", () => {
  assert.equal(viewMode("model/gltf-binary"), "model");
});

test("a plain GLB is accepted", () => {
  assert.deepEqual(glbCheck(glb({ asset: { version: "2.0" }, buffers: [{ byteLength: 12 }], images: [{ uri: "data:image/png;base64,AAAA" }] })), { ok: true });
});

test("compressed, external and malformed GLBs are refused", () => {
  for (const ext of ["KHR_draco_mesh_compression", "EXT_meshopt_compression", "KHR_texture_basisu"])
    assert.deepEqual(glbCheck(glb({ asset: { version: "2.0" }, extensionsUsed: [ext] })), { ok: false, reason: "compressed" }, ext);
  assert.deepEqual(glbCheck(glb({ asset: { version: "2.0" }, buffers: [{ uri: "https://cdn.example/x.bin", byteLength: 1 }] })), { ok: false, reason: "external" });
  assert.deepEqual(glbCheck(glb({ asset: { version: "2.0" }, images: [{ uri: "//cdn.example/x.png" }] })), { ok: false, reason: "external" });
  assert.deepEqual(glbCheck(glb({ asset: {} }, { version: 1 })), { ok: false, reason: "not_glb" });
  assert.deepEqual(glbCheck(glb({ asset: {} }, { lie: 4 })), { ok: false, reason: "not_glb" });
  assert.deepEqual(glbCheck(new ArrayBuffer(8)), { ok: false, reason: "not_glb" });
  assert.deepEqual(glbCheck(new TextEncoder().encode("<html><script>alert(1)</script></html> padding padding").buffer), { ok: false, reason: "not_glb" });
});

test("INT-R024: files too large to open in the page are download-only (the browser would hold them whole in memory)", async () => {
  const { tooLargeToView, VIEW_MAX_BYTES } = await import("../../src/lib/artifact_view.ts");
  const MB = 1024 * 1024;
  assert.equal(tooLargeToView("model", VIEW_MAX_BYTES.model), false);
  assert.equal(tooLargeToView("model", VIEW_MAX_BYTES.model + 1), true);
  assert.equal(tooLargeToView("pdf", 49 * MB), false);
  assert.equal(tooLargeToView("pdf", 51 * MB), true);
  assert.equal(tooLargeToView("image", 30 * MB), true);
  assert.equal(tooLargeToView("model", undefined), true);          // size unknown: not opened blindly
  assert.equal(tooLargeToView("download", 1), false);
  assert.ok(VIEW_MAX_BYTES.model <= 50 * MB && VIEW_MAX_BYTES.image <= 25 * MB);
});
