"use client";

// M56.S01.T002 document template designer (pdfme, MIT). The pdfme bundle loads only on this route (dynamic import).
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiClient } from "@/lib/api";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { tx, txApi } from "@/lib/i18n/core";

const B = "/api/v1/document-templates";
const DOC_TYPES = ["SALES_INVOICE", "DELIVERY_NOTE", "POS_RECEIPT", "QUOTE", "PO", "GRN", "PAYSLIP", "LOT_LABEL", "CRATE_LABEL"] as const;
const LOCALES = ["en", "sw", "tr"] as const;
type Row = { id: string; doc_type: string; locale: string; version: number; status: string; name: string; created_at: string };
type Designer = { getTemplate: () => unknown; updateTemplate: (t: unknown) => void; destroy: () => void };

const docLabel = (d: string) => ({
  SALES_INVOICE: tx("Sales invoice"), DELIVERY_NOTE: tx("Delivery note"), POS_RECEIPT: tx("POS receipt"), QUOTE: tx("Quotation"),
  PO: tx("Purchase order"), GRN: tx("Goods received note"), PAYSLIP: tx("Payslip"), LOT_LABEL: tx("Lot label"), CRATE_LABEL: tx("Crate label"),
} as Record<string, string>)[d] || d;

const errText = (e: unknown) => {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? txApi(d) : tx("Request failed");
};

function Designer() {
  const qc = useQueryClient();
  const box = useRef<HTMLDivElement>(null);
  const designer = useRef<Designer | null>(null);
  const [docType, setDocType] = useState<string>("SALES_INVOICE");
  const [locale, setLocale] = useState<string>("en");
  const [name, setName] = useState("");
  const [source, setSource] = useState<string>("builtin");
  const [pdfUrl, setPdfUrl] = useState<string | null>(null);
  const [msg, setMsg] = useState<string>("");
  const [recordId, setRecordId] = useState("");

  const { data: rows = [] } = useQuery<Row[]>({ queryKey: ["document-templates"], queryFn: async () => (await apiClient.get(B)).data });
  const versions = rows.filter((r) => r.doc_type === docType && r.locale === locale);

  // load the chosen template (built-in or a saved version) into the designer
  useEffect(() => {
    let gone = false;
    (async () => {
      const url = source === "builtin" ? `${B}/builtin/${docType}?locale=${locale}` : `${B}/${source}`;
      const tpl = (await apiClient.get(url)).data.template_json;
      if (gone || !box.current) return;
      if (designer.current) { designer.current.updateTemplate(tpl); return; }
      const [{ Designer: D }, s] = await Promise.all([import("@pdfme/ui"), import("@pdfme/schemas")]);
      if (gone || !box.current) return;
      const plugins = { text: s.text, multiVariableText: s.multiVariableText, table: s.table, image: s.image, line: s.line,
        rectangle: s.rectangle, qrcode: s.barcodes.qrcode, code128: s.barcodes.code128, ean13: s.barcodes.ean13,
        gs1datamatrix: s.barcodes.gs1datamatrix };
      // pdfme only fetches absolute http(s) URLs; a relative path reached fontkit as text ("Unknown font format")
      const ttf = async (f: string) => (await fetch(`/fonts/noto-sans/${f}`)).arrayBuffer();
      const [reg, bold] = await Promise.all([ttf("NotoSans-Regular.ttf"), ttf("NotoSans-Bold.ttf")]);
      if (gone || !box.current) return;
      const font = { NotoSans: { data: reg, fallback: true }, NotoSansBold: { data: bold } };
      designer.current = new D({ domContainer: box.current, template: tpl, plugins, options: { font } }) as unknown as Designer;
    })().catch((e) => setMsg(errText(e)));
    return () => { gone = true; };
  }, [docType, locale, source]);

  // a11y patch for the third-party designer DOM (antd + dnd-kit): name icon-only buttons, make the canvas scroller
  // keyboard-reachable and drop role=button from dnd-kit wrappers that contain interactive children.
  useEffect(() => {
    const root = box.current;
    if (!root) return;
    const patch = () => {
      root.querySelectorAll<HTMLElement>("button").forEach((b) => {
        if (b.getAttribute("aria-label") || b.textContent?.trim() || b.getAttribute("aria-labelledby")) return;
        const icon = b.querySelector<HTMLElement>("[aria-label], [class*='anticon-']");
        const iconName = (icon?.className?.toString().match(/anticon-([a-z-]+)/) || [])[1];
        const label = b.title || icon?.getAttribute("aria-label")
          || (b.classList.contains("pdfme-designer-sidebar-toggle") ? tx("Toggle sidebar")
            : b.classList.contains("ant-dropdown-trigger") ? tx("More options")
              : iconName ? iconName.replace(/-/g, " ") : tx("Designer action"));
        b.setAttribute("aria-label", label);
      });
      root.querySelectorAll<HTMLElement>(".pdfme-designer-canvas").forEach((c) => {
        if (c.tabIndex < 0) c.tabIndex = 0;
        if (!c.getAttribute("aria-label")) { c.setAttribute("role", "region"); c.setAttribute("aria-label", tx("Template canvas")); }
      });
      root.querySelectorAll<HTMLElement>("[role='button'][aria-roledescription='draggable']").forEach((d) => {
        if (d.querySelector("button, a[href], input, select, textarea, [tabindex]:not([tabindex='-1'])")) d.removeAttribute("role");
      });
    };
    patch();
    const mo = new MutationObserver(patch);
    mo.observe(root, { childList: true, subtree: true });
    return () => mo.disconnect();
  }, []);

  useEffect(() => () => { designer.current?.destroy(); designer.current = null; }, []);
  useEffect(() => () => { if (pdfUrl) URL.revokeObjectURL(pdfUrl); }, [pdfUrl]);

  const preview = async () => {
    setMsg("");
    try {
      const r = await apiClient.post(`${B}/preview`, { doc_type: docType, locale, template_json: designer.current?.getTemplate() },
        { responseType: "blob" });
      setPdfUrl(URL.createObjectURL(r.data as Blob));
    } catch {
      setMsg(tx("Preview failed"));
    }
  };
  const save = async () => {
    setMsg("");
    try {
      const r = await apiClient.post(B, { doc_type: docType, locale, name: name || docLabel(docType), template_json: designer.current?.getTemplate() });
      await qc.invalidateQueries({ queryKey: ["document-templates"] });
      setSource(r.data.id);
      setMsg(tx("Draft v{version} saved", { version: r.data.version }));
    } catch (e) { setMsg(errText(e)); }
  };
  const approve = async (id: string) => {
    setMsg("");
    try {
      await apiClient.post(`${B}/${id}/approve`);
      await qc.invalidateQueries({ queryKey: ["document-templates"] });
      setMsg(tx("Approved"));
    } catch (e) { setMsg(errText(e)); }
  };
  const renderRecord = async () => {
    setMsg("");
    try {
      const r = await apiClient.get(`${B}/render/${docType}/${recordId.trim()}?locale=${locale}`, { responseType: "blob" });
      setPdfUrl(URL.createObjectURL(r.data as Blob));
    } catch {
      setMsg(tx("Render failed"));
    }
  };

  return (
    <div className="p-6 space-y-4">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("Document templates")}</h1>
        <p className="text-sm text-gray-500 mt-1">{tx("Design a template, preview it with sample data, save a draft and have a second user approve it.")}</p>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">{tx("Document")}
          <select aria-label={tx("Document")} className="block border rounded px-2 py-1" value={docType}
            onChange={(e) => { setDocType(e.target.value); setSource("builtin"); setPdfUrl(null); }}>
            {DOC_TYPES.map((d) => <option key={d} value={d}>{docLabel(d)}</option>)}
          </select>
        </label>
        <label className="text-sm">{tx("Language")}
          <select aria-label={tx("Language")} className="block border rounded px-2 py-1" value={locale}
            onChange={(e) => { setLocale(e.target.value); setSource("builtin"); }}>
            {LOCALES.map((l) => <option key={l} value={l}>{l.toUpperCase()}</option>)}
          </select>
        </label>
        <label className="text-sm">{tx("Start from")}
          <select aria-label={tx("Start from")} className="block border rounded px-2 py-1" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="builtin">{tx("Built-in layout")}</option>
            {versions.map((v) => <option key={v.id} value={v.id}>{`v${v.version} · ${v.status} · ${v.name}`}</option>)}
          </select>
        </label>
        <button onClick={preview} className="px-3 py-1.5 border rounded text-sm">{tx("Preview")}</button>
        <PermissionGuard permission="document_templates.manage">
          <input aria-label={tx("Template name")} placeholder={tx("Template name")} className="border rounded px-2 py-1 text-sm"
            value={name} onChange={(e) => setName(e.target.value)} />
          <button onClick={save} className="px-3 py-1.5 bg-indigo-600 text-white rounded text-sm">{tx("Save draft")}</button>
        </PermissionGuard>
        {msg && <span role="status" className="text-sm text-gray-700">{msg}</span>}
      </div>
      <div className="grid grid-cols-1 xl:grid-cols-3 gap-4">
        <div ref={box} data-testid="pdfme-designer" className="xl:col-span-2 border rounded" style={{ height: 720 }} />
        <div className="space-y-4">
          <section className="border rounded p-3">
            <h2 className="font-semibold text-sm mb-2">{tx("Versions")}</h2>
            {versions.length === 0 && <p className="text-sm text-gray-500">{tx("No saved versions yet; the built-in layout is used.")}</p>}
            <ul className="space-y-1">
              {versions.map((v) => (
                <li key={v.id} className="flex items-center justify-between text-sm">
                  <span>{`v${v.version} · ${v.name}`} <em className="text-gray-500">{v.status}</em></span>
                  {v.status === "DRAFT" && (
                    <PermissionGuard permission="document_templates.approve">
                      <button onClick={() => approve(v.id)} className="px-2 py-0.5 border rounded text-xs">{tx("Approve")}</button>
                    </PermissionGuard>
                  )}
                </li>
              ))}
            </ul>
          </section>
          <section className="border rounded p-3 space-y-2">
            <h2 className="font-semibold text-sm">{tx("Print a record")}</h2>
            <input aria-label={tx("Record ID")} placeholder={tx("Record ID")} className="border rounded px-2 py-1 text-sm w-full"
              value={recordId} onChange={(e) => setRecordId(e.target.value)} />
            <button onClick={renderRecord} disabled={!recordId.trim()} className="px-3 py-1.5 border rounded text-sm">{tx("Render PDF")}</button>
          </section>
          {pdfUrl && <iframe title={tx("PDF preview")} src={pdfUrl} className="w-full border rounded" style={{ height: 480 }} />}
        </div>
      </div>
    </div>
  );
}

export default function DocumentTemplatesPage() {
  return (
    <RequirePermission permission="document_templates.view">
      <Designer />
    </RequirePermission>
  );
}
