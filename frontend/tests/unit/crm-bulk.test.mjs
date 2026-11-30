// M52 G13: CRM bulk edit. Only the fields the user set are sent; a refusal is explained and nothing is claimed as saved;
// row selection toggles one or all.
import assert from "node:assert/strict";
import { test } from "node:test";

const m = await import("../../src/lib/crm_bulk.ts");

test("only the fields that were set are sent", () => {
  assert.deepEqual(m.buildChanges(m.EMPTY_BULK), {});
  assert.deepEqual(m.buildChanges({ ...m.EMPTY_BULK, owner: "u-1" }), { assigned_rep_id: "u-1" });
  assert.deepEqual(m.buildChanges({ ...m.EMPTY_BULK, owner: "u-1", temperature: "HOT", nextActionDate: "2026-12-05" }),
    { assigned_rep_id: "u-1", temperature: "HOT", next_action_date: "2026-12-05" });
  assert.deepEqual(m.buildChanges({ ...m.EMPTY_BULK, team: "t-1", territory: "r-1" }), { sales_team_id: "t-1", territory_id: "r-1" });
});

test("a refusal names how many records blocked it, and never reads as a partial save", () => {
  const denied = m.refusal(403, { error: "bulk_edit_refused", records: [{ id: "a", status: 403 }, { id: "b", status: 403 }] });
  assert.deepEqual(denied, { key: "Nothing was changed: you may not edit {n} of the selected records.", values: { n: 2 } });
  const gone = m.refusal(404, { error: "records_not_found", ids: ["a"] });
  assert.deepEqual(gone, { key: "Nothing was changed: {n} of the selected records no longer exist. Reload the list.", values: { n: 1 } });
  assert.deepEqual(m.refusal(422, "Invalid change: temperature"), { key: "Invalid change: temperature" });   // the server's own text
  assert.deepEqual(m.refusal(undefined, undefined), { key: "Nothing was changed: the bulk edit failed." });  // offline / no response
  assert.deepEqual(m.refusal(403, "Required permission is missing."), { key: "Required permission is missing." });
});

test("row selection: toggle one, select all, clear all", () => {
  assert.deepEqual(m.toggle([], "a"), ["a"]);
  assert.deepEqual(m.toggle(["a", "b"], "a"), ["b"]);
  assert.deepEqual(m.toggleAll(["a"], ["a", "b", "c"]), ["a", "b", "c"]);   // some selected -> all
  assert.deepEqual(m.toggleAll(["a", "b", "c"], ["a", "b", "c"]), []);      // all selected -> none
  assert.deepEqual(m.toggleAll([], []), []);                                 // an empty list selects nothing
});
