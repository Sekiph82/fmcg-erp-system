// M52 R06: a persona-matrix action testid must sit on the permission-gated control itself.
// On logistics/arrivals it was on the always-rendered empty-state box, so roles without logistics.create "saw" the create control.
import { readFileSync } from "node:fs";
import { test } from "node:test";
import assert from "node:assert/strict";

test("logistics arrivals: the create testid is only on the control gated by logistics.create", () => {
  const src = readFileSync(new URL("../../src/app/dashboard/logistics/arrivals/page.tsx", import.meta.url), "utf8");
  const lines = src.split("\n").filter((l) => l.includes('data-testid="m52-logistics-create"'));
  assert.equal(lines.length, 1);
  assert.match(lines[0], /canCreateClearance\s*&&\s*<Button data-testid="m52-logistics-create"/);
  assert.match(src, /const canCreateClearance = hasPermission\("logistics\.create"\)/);
});
