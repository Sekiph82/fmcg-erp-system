// M52 G30: client-side CSV exports (payroll reports, ESG reports) quote fields and neutralise spreadsheet formulas.
import assert from "node:assert/strict";
import { test } from "node:test";

const { toCsv } = await import("../../src/lib/csv.ts");

test("quotes commas, quotes and line breaks; keeps numbers", () => {
  const csv = toCsv([{ name: "Wanjiru, Achieng", note: 'said "ok"\nlater', net: -1250.5, gross: "-300.00", none: null }]);
  assert.equal(csv, 'name,note,net,gross,none\r\n"Wanjiru, Achieng","said ""ok""\nlater",-1250.5,-300.00,');
});

test("formula-like text gets a leading apostrophe", () => {
  assert.equal(toCsv([{ a: "=HYPERLINK(\"x\")", b: "+A1+A2", c: "@SUM(A1)", d: "-x" }]).split("\r\n")[1], `"'=HYPERLINK(""x"")",'+A1+A2,'@SUM(A1),'-x`);
});

test("no rows gives an empty string", () => assert.equal(toCsv([]), ""));
