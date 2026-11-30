// CRM bulk edit (M52 G13): what is sent and how a refusal is explained. No imports, so node can unit-test it
// (tests/unit/crm-bulk.test.mjs). The server applies all changes or none (POST /crm/records/bulk-edit).

export interface BulkForm { owner: string; temperature: string; nextActionDate: string; team: string; territory: string }
export const EMPTY_BULK: BulkForm = { owner: "", temperature: "", nextActionDate: "", team: "", territory: "" };

/** Only the fields the user actually set; an empty field means "leave as it is". */
export function buildChanges(f: BulkForm): Record<string, string> {
  const out: Record<string, string> = {};
  if (f.owner) out.assigned_rep_id = f.owner;
  if (f.temperature) out.temperature = f.temperature;
  if (f.nextActionDate) out.next_action_date = f.nextActionDate;
  if (f.team) out.sales_team_id = f.team;
  if (f.territory) out.territory_id = f.territory;
  return out;
}

/** Message key (English catalogue text) and its values for a refused bulk edit. */
export function refusal(status: number | undefined, detail: unknown): { key: string; values?: Record<string, string | number> } {
  const d = (detail ?? {}) as { error?: string; records?: unknown[]; ids?: unknown[] };
  if (status === 403 && d.error === "bulk_edit_refused")
    return { key: "Nothing was changed: you may not edit {n} of the selected records.", values: { n: d.records?.length ?? 0 } };
  if (status === 404 && d.error === "records_not_found")
    return { key: "Nothing was changed: {n} of the selected records no longer exist. Reload the list.", values: { n: d.ids?.length ?? 0 } };
  if (typeof detail === "string" && detail) return { key: detail };
  return { key: "Nothing was changed: the bulk edit failed." };
}

/** Toggle one id. */
export function toggle(selected: string[], id: string): string[] {
  return selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id];
}

/** Select every listed id, or clear the selection when all of them are already selected. */
export function toggleAll(selected: string[], listed: string[]): string[] {
  return listed.length > 0 && listed.every((id) => selected.includes(id)) ? [] : [...listed];
}
