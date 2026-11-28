"use client";
import { useEffect, useState } from "react";
import { customFieldsApi, CustomFieldDefinition } from "@/lib/custom_fields";
import { tx } from "@/lib/i18n/core";
import type { CRMRecord } from "@/lib/crm_pipeline";

/** CRM-2: custom-field filter (only fields with filterable_flag) and list-view columns for a CRM record list. */
export function useCrmCustomFields() {
  const [fields, setFields] = useState<CustomFieldDefinition[]>([]);
  const [cfField, setCfField] = useState("");
  const [cfValue, setCfValue] = useState("");
  const [cfCols, setCfCols] = useState<string[]>([]);
  useEffect(() => {
    customFieldsApi.listFields({ entity_type: "crm_record", active_only: true }).then(setFields).catch(() => setFields([]));
  }, []);
  const visible = fields.filter(f => !f.sensitive_flag);
  const columns = visible.filter(f => cfCols.includes(f.field_code));
  const params = {
    cf_field: cfField && cfValue ? cfField : undefined,
    cf_value: cfField && cfValue ? cfValue : undefined,
    cf_columns: cfCols.length ? cfCols.join(",") : undefined,
  };
  return { fields: visible, cfField, setCfField, cfValue, setCfValue, cfCols, setCfCols, columns, params };
}

export type CrmCustomFields = ReturnType<typeof useCrmCustomFields>;

export function CrmCustomFieldControls({ cf }: { cf: CrmCustomFields }) {
  const filterable = cf.fields.filter(f => f.filterable_flag);
  const picked = filterable.find(f => f.field_code === cf.cfField);
  if (!cf.fields.length) return null;
  return (
    <div className="flex flex-wrap gap-3 items-center">
      {filterable.length > 0 && (
        <>
          <select aria-label={tx("Filter by custom field")} value={cf.cfField}
            onChange={e => { cf.setCfField(e.target.value); cf.setCfValue(""); }}
            className="text-sm border rounded-lg px-2 py-1.5">
            <option value="">{tx("Custom field filter")}</option>
            {filterable.map(f => <option key={f.custom_field_id} value={f.field_code}>{f.field_label}</option>)}
          </select>
          {picked && (picked.field_type === "select" || picked.field_type === "multi_select" ? (
            <select aria-label={tx("Custom field value")} value={cf.cfValue} onChange={e => cf.setCfValue(e.target.value)}
              className="text-sm border rounded-lg px-2 py-1.5">
              <option value="">{tx("Any value")}</option>
              {picked.options.map(o => <option key={o.option_id} value={o.option_value}>{o.option_label}</option>)}
            </select>
          ) : (
            <input aria-label={tx("Custom field value")} value={cf.cfValue} onChange={e => cf.setCfValue(e.target.value)}
              placeholder={tx("Value")} className="text-sm border rounded-lg px-2 py-1.5" />
          ))}
        </>
      )}
      <details className="relative">
        <summary className="text-sm border rounded-lg px-2 py-1.5 cursor-pointer select-none">{tx("Custom field columns")}</summary>
        <div className="absolute z-10 mt-1 bg-white border rounded-lg shadow p-2 space-y-1 min-w-48">
          {cf.fields.map(f => (
            <label key={f.custom_field_id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={cf.cfCols.includes(f.field_code)}
                onChange={e => cf.setCfCols(e.target.checked ? [...cf.cfCols, f.field_code] : cf.cfCols.filter(c => c !== f.field_code))} />
              {f.field_label}
            </label>
          ))}
        </div>
      </details>
    </div>
  );
}

export function crmCfHeaders(cf: CrmCustomFields) {
  return cf.columns.map(f => <th key={f.field_code} className="px-3 py-2 text-left">{f.field_label}</th>);
}

export function crmCfCells(cf: CrmCustomFields, rec: CRMRecord) {
  return cf.columns.map(f => (
    <td key={f.field_code} className="px-3 py-2 text-xs text-gray-600">{rec.custom_fields?.[f.field_code] ?? "—"}</td>
  ));
}
