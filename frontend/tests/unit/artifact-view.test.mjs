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
