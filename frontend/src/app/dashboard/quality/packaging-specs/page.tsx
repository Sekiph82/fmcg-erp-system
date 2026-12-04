"use client";
// M57.S03.T006 ERP release gate for PackLab packaging specifications (imported DRAFT -> first article -> independent approval).
import { useCallback, useEffect, useState } from "react";
import { apiClient } from "@/lib/api";
import { idpStepUp, stepUp, takeIdpStepUp } from "@/lib/twoFactor";
import { RequirePermission, PermissionGuard } from "@/components/PermissionGuard";
import { tx } from "@/lib/i18n/core";

type Spec = { id: string; status: string; family: string; content_sha256: string; source_revision_id: string; designed_dimensions: number;
  first_article_recorded: boolean; approved_by: string | null; material?: { code: string; name: string } | null };
type Dim = { name: string; nominal: { value: string; unit: string }; tolerance_minus?: { value: string }; tolerance_plus?: { value: string };
  evidence: { provenance: string; scale_state: string } };
type Detail = Spec & { dimensions: Dim[]; first_article: { reference: string; measurements: { name: string; value: string; unit: string }[] } | null;
  artifacts: { id: string; file_name: string; kind: string | null }[] };
const err = (e: unknown) => {
  const d = (e as { response?: { data?: { detail?: unknown } } }).response?.data?.detail;
  if (typeof d === "string") return d;
  if (d && typeof d === "object" && "message" in d) return String((d as { message: unknown }).message);
  return tx("Something went wrong.");
};

function Gate() {
  const [specs, setSpecs] = useState<Spec[] | null>(null);
  const [open, setOpen] = useState<Detail | null>(null);
  const [ref, setRef] = useState("");
  const [meas, setMeas] = useState<Record<string, { value: string; cal: string }>>({});
  const [code, setCode] = useState("");
  const [idpToken, setIdpToken] = useState<string | null>(null);   // from the POVU sign-in confirmation
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => { apiClient.get("/api/v1/packaging-specs").then((r) => setSpecs(r.data)).catch((e) => setMsg(err(e))); }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {   // the IdP confirmation returns to ?open=<spec id>
    const id = new URLSearchParams(window.location.search).get("open");
    if (id) show(id);
    const t = takeIdpStepUp("packaging_spec.approve");
    if (t) { setIdpToken(t); setMsg(tx("Confirmed with your POVU sign-in for this action.")); }
  }, []);
  const show = (id: string) => apiClient.get(`/api/v1/packaging-specs/${id}`).then((r) => { setOpen(r.data); setMeas({}); setRef(""); setCode(""); }).catch((e) => setMsg(err(e)));
  const designed = open?.dimensions.filter((d) => d.evidence.provenance === "designed") ?? [];
  const recordFA = () => open && apiClient.post(`/api/v1/packaging-specs/${open.id}/first-article`, {
    reference: ref,
    measurements: designed.map((d) => ({ name: d.name, value: meas[d.name]?.value ?? "", unit: d.nominal.unit, scale_state: "metric_verified", calibration_ref: meas[d.name]?.cal ?? "" })),
  }).then(() => { setMsg(tx("First-article evidence recorded.")); show(open.id); load(); }).catch((e) => setMsg(err(e)));
  const approve = async () => {
    if (!open) return;
    try {
      const token = idpToken ?? (await stepUp(code, "packaging_spec.approve")).stepup_token ?? "";
      await apiClient.post(`/api/v1/packaging-specs/${open.id}/approve`, {}, { headers: { "X-Step-Up-Token": token } });
      setMsg(tx("Specification approved for production.")); show(open.id); load();
    } catch (e) { setMsg(err(e)); }
  };
  const download = (id: string) => apiClient.get(`/api/v1/packaging-specs/artifacts/${id}/download-url`).then((r) => window.open(r.data.url, "_blank", "noopener")).catch((e) => setMsg(err(e)));

  return (
    <div className="max-w-6xl mx-auto py-6 px-4 space-y-4 text-sm">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">{tx("Packaging specifications from PackLab")}</h1>
        <p className="text-gray-500 mt-1">{tx("Imported releases stay DRAFT until a quality approver other than the PackLab approver releases them with a second factor. Designed dimensions need first-article measurements first.")}</p>
      </div>
      {msg && <p role="status" className="text-indigo-700">{msg}</p>}
      <div className="grid md:grid-cols-2 gap-4">
        <div className="bg-white rounded-xl border divide-y" data-testid="packaging-spec-list">
          {!specs && <p className="p-3">{tx("Loading…")}</p>}
          {specs?.length === 0 && <p className="p-3 text-gray-500">{tx("No packaging specifications imported yet.")}</p>}
          {specs?.map((s) => (
            <button key={s.id} onClick={() => show(s.id)} className={`w-full text-left p-3 hover:bg-gray-50 ${open?.id === s.id ? "bg-indigo-50" : ""}`}>
              <div className="flex gap-2 items-center"><b>{s.material ? `${s.material.code}` : s.family}</b>
                <span className={`px-2 rounded text-xs ${s.status === "APPROVED" ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>{s.status}</span></div>
              <div className="text-xs text-gray-500 break-all">{s.family} · {tx("PackLab revision")} {s.source_revision_id}{s.designed_dimensions > 0 && !s.first_article_recorded ? ` · ${tx("first article needed")}` : ""}</div>
            </button>
          ))}
        </div>
        {open && <div className="bg-white rounded-xl border p-3 space-y-3" data-testid="packaging-spec-detail">
          <h2 className="font-semibold">{open.material ? `${open.material.code} · ${open.material.name}` : open.family} <span className="text-xs text-gray-500">({open.status})</span></h2>
          <p className="text-xs text-gray-500 break-all">{tx("Release digest")} {open.content_sha256}</p>
          <table className="text-xs w-full"><thead><tr className="text-left"><th>{tx("Dimension")}</th><th>{tx("Nominal")}</th><th>{tx("Tolerance")}</th><th>{tx("Evidence")}</th></tr></thead>
            <tbody>{open.dimensions.map((d) => <tr key={d.name} className="border-t"><td>{d.name}</td><td>{d.nominal.value} {d.nominal.unit}</td>
              <td>-{d.tolerance_minus?.value ?? "0"} / +{d.tolerance_plus?.value ?? "0"}</td><td>{d.evidence.provenance} · {d.evidence.scale_state}</td></tr>)}</tbody></table>
          {open.artifacts.length > 0 && <div className="text-xs space-x-2">{tx("Files")}: {open.artifacts.map((a) => <button key={a.id} className="underline text-indigo-700" onClick={() => download(a.id)}>{a.file_name}</button>)}</div>}
          {open.status === "DRAFT" && designed.length > 0 && <PermissionGuard permission="quality.create">
            <fieldset data-testid="m52-quality-create" className="border rounded p-2 space-y-1"><legend className="text-xs font-semibold px-1">{tx("First-article measurements (calibrated instrument)")}</legend>
              {open.first_article && <p className="text-xs text-emerald-700">{tx("Recorded: {ref}", { ref: open.first_article.reference })}</p>}
              <input aria-label={tx("First-article report number")} className="border rounded px-2 py-1 text-xs w-full" placeholder={tx("First-article report number")} value={ref} onChange={(e) => setRef(e.target.value)} />
              {designed.map((d) => <div key={d.name} className="flex gap-1 items-center text-xs"><span className="w-32 truncate">{d.name} ({d.nominal.unit})</span>
                <input aria-label={tx("Measured {name}", { name: d.name })} className="border rounded px-1 w-20" value={meas[d.name]?.value ?? ""} onChange={(e) => setMeas({ ...meas, [d.name]: { value: e.target.value, cal: meas[d.name]?.cal ?? "" } })} />
                <input aria-label={tx("Calibration reference for {name}", { name: d.name })} className="border rounded px-1 flex-1" placeholder={tx("Calibration reference")} value={meas[d.name]?.cal ?? ""} onChange={(e) => setMeas({ ...meas, [d.name]: { value: meas[d.name]?.value ?? "", cal: e.target.value } })} /></div>)}
              <button className="border rounded px-3 py-1 text-xs" disabled={!ref.trim()} onClick={recordFA}>{tx("Record first article")}</button>
            </fieldset></PermissionGuard>}
          {open.status === "DRAFT" && <PermissionGuard permission="quality.approve">
            <div data-testid="m52-quality-approve" className="flex gap-2 items-center"><input aria-label={tx("2FA code")} className="border rounded px-2 py-1 w-28" placeholder={tx("2FA code")} value={code} onChange={(e) => setCode(e.target.value)} />
              <button className="bg-emerald-700 text-white rounded px-3 py-1 disabled:opacity-40" disabled={!idpToken && code.length < 6} onClick={approve}>{tx("Approve for production")}</button>
              {!idpToken && <button className="border border-indigo-700 text-indigo-700 rounded px-3 py-1"
                onClick={() => idpStepUp("packaging_spec.approve", `/dashboard/quality/packaging-specs?open=${open.id}`)}>{tx("Confirm with POVU sign-in")}</button>}</div>
          </PermissionGuard>}
        </div>}
      </div>
    </div>
  );
}

export default function PackagingSpecsPage() {
  return <RequirePermission permission="quality.view"><Gate /></RequirePermission>;
}
