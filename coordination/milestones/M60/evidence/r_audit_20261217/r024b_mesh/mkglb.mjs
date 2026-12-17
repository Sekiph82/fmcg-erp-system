import fs from "node:fs";
const { meshToGlb } = await import(process.argv[2]);
// synthetic POVU bottle-cap-like part: a 24-sided cylinder, 28 mm across, 12 mm high (ASCII STL)
const n = 24, r = 14, h = 12; let s = "solid povu_cap\n";
const P = (a, z) => [r * Math.cos(a), r * Math.sin(a), z];
const f = (a, b, c) => { s += " facet normal 0 0 0\n  outer loop\n" + [a, b, c].map((p) => `   vertex ${p.join(" ")}\n`).join("") + "  endloop\n endfacet\n"; };
for (let i = 0; i < n; i++) {
  const a0 = (2 * Math.PI * i) / n, a1 = (2 * Math.PI * (i + 1)) / n;
  f(P(a0, 0), P(a1, 0), P(a1, h)); f(P(a0, 0), P(a1, h), P(a0, h));
  f([0, 0, h], P(a0, h), P(a1, h)); f([0, 0, 0], P(a1, 0), P(a0, 0));
}
s += "endsolid povu_cap\n";
const out = meshToGlb("stl", new TextEncoder().encode(s).buffer);
fs.writeFileSync(process.argv[3], Buffer.from(out.glb));
console.log("triangles", out.triangles);
