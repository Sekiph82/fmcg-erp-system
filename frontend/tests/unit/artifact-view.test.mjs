// M60 INT-127: PackLab files are shown only when safe: PNG/JPEG/SVG as images, PDF in the browser viewer, the rest download-only.
import assert from "node:assert/strict";
import { test } from "node:test";

const { viewMode, svgIsPassive } = await import("../../src/lib/artifact_view.ts");

test("view modes by media type", () => {
  for (const t of ["image/png", "image/jpeg", "image/svg+xml"]) assert.equal(viewMode(t), "image");
  assert.equal(viewMode("application/pdf"), "pdf");
  for (const t of ["model/step", "image/vnd.dxf", "application/json", "text/html", undefined]) assert.equal(viewMode(t), "download");
  for (const t of ["model/stl", "application/sla", "model/obj"]) assert.equal(viewMode(t), "mesh");   // INT-R024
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

// INT-R024: STL / OBJ preview. Parsed and checked here, then shown as a generated GLB; hostile or oversized geometry is refused.
const { meshToGlb, MESH_MAX_TRIANGLES, tooLargeToView: tooLarge2 } = await import("../../src/lib/artifact_view.ts");

function binStl(tris, { count = tris.length, extra = 0 } = {}) {
  const buf = new ArrayBuffer(84 + 50 * tris.length + extra);
  const v = new DataView(buf);
  v.setUint32(80, count, true);
  tris.forEach((t, i) => t.forEach((x, k) => v.setFloat32(84 + i * 50 + 12 + k * 4, x, true)));
  return buf;
}
const enc = (s) => new TextEncoder().encode(s).buffer;
function glbJson(buf) {
  const v = new DataView(buf);
  return JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 20, v.getUint32(12, true))));
}
const TRI = [0, 0, 0, 10, 0, 0, 0, 5, 0];

test("binary STL becomes a well-formed, self-contained GLB", () => {
  const r = meshToGlb("stl", binStl([TRI, [0, 0, 1, 10, 0, 1, 0, 5, 2]]));
  assert.equal(r.ok, true);
  assert.equal(r.triangles, 2);
  assert.deepEqual(glbCheck(r.glb), { ok: true });
  const j = glbJson(r.glb);
  assert.equal(j.accessors[0].count, 6);
  assert.deepEqual(j.accessors[0].min, [0, 0, 0]);
  assert.deepEqual(j.accessors[0].max, [10, 5, 2]);
  assert.ok(j.buffers.every((b) => b.uri === undefined), "no external buffer");
});

test("ASCII STL and OBJ (polygons, negative indices) are read; OBJ material links are ignored", () => {
  const ascii = "solid part\n facet normal 0 0 1\n outer loop\n vertex 0 0 0\n vertex 1 0 0\n vertex 0 1 0\n endloop\n endfacet\nendsolid part\n";
  assert.equal(meshToGlb("stl", enc(ascii)).triangles, 1);
  const obj = "mtllib https://evil.example/x.mtl\nusemtl skin\nv 0 0 0\nv 1 0 0\nv 1 1 0\nv 0 1 0\nvt 0 0\nf 1/1 2/1 3/1 4/1\nf -4 -3 -2\n";
  const r = meshToGlb("obj", enc(obj));
  assert.equal(r.ok, true);
  assert.equal(r.triangles, 3);
  assert.ok(!new TextDecoder().decode(new Uint8Array(r.glb)).includes("evil.example"));
});

test("hostile or broken geometry is refused, never shown", () => {
  assert.deepEqual(meshToGlb("stl", binStl([TRI], { count: 7 })), { ok: false, reason: "not_mesh" });     // count does not match size
  assert.deepEqual(meshToGlb("stl", binStl([[NaN, 0, 0, 1, 0, 0, 0, 1, 0]])), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("stl", binStl([[Infinity, 0, 0, 1, 0, 0, 0, 1, 0]])), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("stl", binStl([])), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("stl", enc("solid x\n vertex 0 0 0\n vertex 1 0 0\nendsolid\n")), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("stl", enc("solid x\n vertex 0 0 0\n vertex 1e999 0 0\n vertex 0 1 0\nendsolid\n")), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("stl", enc("<html>not a mesh</html>")), { ok: false, reason: "not_mesh" });
  assert.deepEqual(meshToGlb("obj", enc("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 9\n")), { ok: false, reason: "bad_geometry" });   // index out of range
  assert.deepEqual(meshToGlb("obj", enc("v 0 0 0\nv 1 0 0\nf 1 2\n")), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("obj", enc("v 0 0 nan\n")), { ok: false, reason: "bad_geometry" });
  assert.deepEqual(meshToGlb("obj", enc("# nothing here\n")), { ok: false, reason: "not_mesh" });
});

test("a mesh above the triangle cap or the byte cap is download-only", () => {
  const n = MESH_MAX_TRIANGLES + 1;
  const big = new ArrayBuffer(84 + 50 * n);
  new DataView(big).setUint32(80, n, true);
  assert.deepEqual(meshToGlb("stl", big), { ok: false, reason: "too_large" });
  assert.deepEqual(meshToGlb("obj", enc("v 0 0 0\nv 1 0 0\nv 0 1 0\n" + "f 1 2 3\n".repeat(n))), { ok: false, reason: "too_large" });
  assert.equal(tooLarge2("mesh", 60 * 1024 * 1024), true);
  assert.equal(tooLarge2("mesh", 5 * 1024 * 1024), false);
});
