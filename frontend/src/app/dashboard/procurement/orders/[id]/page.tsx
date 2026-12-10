"use client";

import { apiClient } from "@/lib/api";
import { ScanInput } from "@/components/ScanInput";
import { resolveBarcode, type BarcodeResolution } from "@/lib/barcode";
import { useState, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";
import { procurementApi, type SupplierPayment } from "@/lib/procurement";
import { warehousesApi } from "@/lib/warehouses";
import { extractApiError } from "@/lib/inventory";
import { Table } from "@/components/ui/Table";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { Input } from "@/components/ui/Input";
import { Select } from "@/components/ui/Select";
import { ToastContainer } from "@/components/ui/Toast";
import { useToast } from "@/hooks/useToast";
import { useAuth } from "@/context/AuthContext";
import { tx } from "@/lib/i18n/core";

const statusVariant = (s: string) =>
  s === "RECEIVED" ? "green"
  : s === "PARTIALLY_RECEIVED" || s === "ORDERED" ? "blue"
  : s === "CANCELLED" ? "red"
  : "blue";

type GRNLineForm = {
  po_line_id: string;
  material_id: string;
  material_name: string;
  ordered_quantity: number;
  unit: string;
  received_quantity: string;
  accepted_quantity: string;
  accepted_volume_m3: string;
  rejected_quantity: string;
  lot_number: string;
  expiry_date: string;
};

export default function PODetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const qc = useQueryClient();
  const { toasts, toast, dismiss } = useToast();
  const { hasPermission } = useAuth();
  const [grnOpen, setGrnOpen] = useState(false);
  const [shipOpen, setShipOpen] = useState(false);
  const [evalOpen, setEvalOpen] = useState(false);
  const [payOpen, setPayOpen] = useState(false);
  const [payForm, setPayForm] = useState({ payment_date: "", amount: "", method: "bank", reference: "", notes: "" });
  const [grnForm, setGrnForm] = useState({ grn_no: "", received_date: "", warehouse_id: "", notes: "" });
  const [grnLines, setGrnLines] = useState<GRNLineForm[]>([]);
  const [shipForm, setShipForm] = useState({
    shipment_no: "", bl_number: "", vessel_name: "", port_of_loading: "",
    port_of_discharge: "", eta: "", customs_ref: "",
    landed_cost_freight: "", landed_cost_insurance: "", landed_cost_duties: "", landed_cost_other: "",
  });
  const [evalForm, setEvalForm] = useState({
    evaluation_date: "", on_time_delivery_score: "", quality_score: "",
    price_competitiveness_score: "", responsiveness_score: "", notes: "",
  });

  const { data: po, isLoading } = useQuery({
    queryKey: ["po", id],
    queryFn: () => procurementApi.getPO(id),
    enabled: !!id,
  });

  const { data: warehouses = [] } = useQuery({
    queryKey: ["warehouses"],
    queryFn: () => warehousesApi.list(0, 100),
    enabled: grnOpen,
  });

  const { data: grns = [] } = useQuery({
    queryKey: ["grns", id],
    queryFn: () => procurementApi.listGRNs({ po_id: id }),
    enabled: !!id,
  });

  const { data: shipment } = useQuery({
    queryKey: ["shipment", id],
    queryFn: () => procurementApi.listShipments({ po_id: id }).then((r) => r[0] ?? null),
    enabled: !!id,
  });

  const { data: payments = [] } = useQuery({
    queryKey: ["po-payments", id],
    queryFn: () => procurementApi.listPayments(id),
    enabled: !!id,
  });

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["po", id] });
    qc.invalidateQueries({ queryKey: ["grns", id] });
    qc.invalidateQueries({ queryKey: ["shipment", id] });
    qc.invalidateQueries({ queryKey: ["pos"] });
    qc.invalidateQueries({ queryKey: ["po-payments", id] });
  };

  const approvePO = useMutation({
    mutationFn: () => procurementApi.approvePO(id),
    onSuccess: () => { invalidate(); toast("success", tx("Approved"), ""); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const markOrdered = useMutation({
    mutationFn: () => procurementApi.markOrdered(id),
    onSuccess: () => { invalidate(); toast("success", tx("Marked as Ordered"), tx("Awaiting delivery.")); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const cancelPO = useMutation({
    mutationFn: () => procurementApi.cancelPO(id),
    onSuccess: () => { invalidate(); toast("success", tx("Cancelled"), ""); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  // M40.S01.T003: scan-driven receipt — an item scan adds one to its PO line; a lot scan sets the lot of the last item.
  // Every scan goes through the shared resolver: a supplier GS1 label ((10) lot, (17) expiry, (310n) net kg) fills
  // the lot and expiry and receives the labelled weight in one scan.
  const [scanMsg, setScanMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const lastLine = useRef<number | null>(null);
  const applyLot = (idx: number, d: BarcodeResolution["data"]) =>
    setGrnLines((ls) => ls.map((r, i) => (i === idx ? { ...r, lot_number: d.lot_number ?? r.lot_number, expiry_date: d.expiry_date ?? r.expiry_date } : r)));
  const grnScan = async (code: string) => {
    let hit: BarcodeResolution | undefined;
    try { hit = await resolveBarcode(code); } catch (e) { setScanMsg({ ok: false, text: (e as Error).message }); return; }
    const idx = hit.data.material_id ? grnLines.findIndex((l) => l.material_id === hit!.data.material_id) : -1;
    if (idx < 0) { setScanMsg({ ok: false, text: hit.data.material_id ? tx("That item is not on this purchase order.") : tx("Scan a material code or the supplier label of a material.") }); return; }
    lastLine.current = idx;
    const add = Number(hit.data.quantity) > 0 && hit.type === "GS1" ? Number(hit.data.quantity) : 1;
    setGrnLines((ls) => ls.map((r, i) => {
      if (i !== idx) return r;
      const received = (parseFloat(r.received_quantity) || 0) + add;
      return { ...r, received_quantity: String(received), accepted_quantity: String(Math.max(0, received - (parseFloat(r.rejected_quantity) || 0))) };
    }));
    if (hit.data.lot_number) applyLot(idx, hit.data);
    setScanMsg({ ok: true, text: `${grnLines[idx].material_name}: +${add}${hit.data.lot_number ? ` · ${tx("Lot")} ${hit.data.lot_number}` : ""}` });
  };
  const lotScan = async (code: string) => {
    if (lastLine.current === null) { setScanMsg({ ok: false, text: tx("Scan an item first, then its lot label.") }); return; }
    const li = lastLine.current;
    // a GS1 lot label gives lot + expiry; anything else is the supplier's lot number as printed (a new lot at receipt)
    let d: BarcodeResolution["data"] = { lot_number: code };
    try {
      const r = await resolveBarcode(code);
      if (r.data.material_id && r.data.material_id !== grnLines[li].material_id) {
        setScanMsg({ ok: false, text: tx("That lot belongs to another material.") });
        return;
      }
      if (r.data.lot_number) d = r.data;
    } catch { /* unknown code: a new supplier lot number */ }
    applyLot(li, d);
    setScanMsg({ ok: true, text: tx("Lot {code} set for {grnLines}", { code: d.lot_number ?? code, grnLines: grnLines[li].material_name }) });
  };

  const createGRN = useMutation({
    mutationFn: () => procurementApi.createGRN({
      ...grnForm,
      po_id: id,
      lines: grnLines.map((l) => ({
        po_line_id: l.po_line_id || undefined,
        material_id: l.material_id || undefined,
        received_quantity: parseFloat(l.received_quantity) || 0,
        accepted_quantity: parseFloat(l.accepted_quantity) || 0,
        accepted_volume_m3: l.accepted_volume_m3.trim()
          ? parseFloat(l.accepted_volume_m3)
          : undefined,
        rejected_quantity: parseFloat(l.rejected_quantity) || 0,
        unit: l.unit,
        lot_number: l.lot_number || undefined,
        expiry_date: l.expiry_date || undefined,
      })),
    }),
    onSuccess: (grn) => {
      invalidate();
      setGrnOpen(false);
      toast("success", tx("GRN created"), tx("{grn_no} — post it to update stock.", { grn_no: grn.grn_no }));
    },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const postGRN = useMutation({
    mutationFn: (grnId: string) => procurementApi.postGRN(grnId),
    onSuccess: () => { invalidate(); toast("success", tx("Posted"), tx("Stock, cost layer, and valuation journal posted together.")); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const postGRNValuation = useMutation({
    mutationFn: (grnId: string) => procurementApi.postGRNValuation(grnId),
    onSuccess: () => { invalidate(); toast("success", tx("Inventory valued"), tx("The GRN valuation journal is posted.")); },
    onError: (e) => toast("error", tx("Valuation failed"), extractApiError(e)),
  });

  const createShipment = useMutation({
    mutationFn: () => procurementApi.createShipment({
      ...shipForm,
      po_id: id,
      landed_cost_freight: shipForm.landed_cost_freight ? parseFloat(shipForm.landed_cost_freight) : undefined,
      landed_cost_insurance: shipForm.landed_cost_insurance ? parseFloat(shipForm.landed_cost_insurance) : undefined,
      landed_cost_duties: shipForm.landed_cost_duties ? parseFloat(shipForm.landed_cost_duties) : undefined,
      landed_cost_other: shipForm.landed_cost_other ? parseFloat(shipForm.landed_cost_other) : undefined,
      eta: shipForm.eta || undefined,
    }),
    onSuccess: () => { invalidate(); setShipOpen(false); toast("success", tx("Shipment linked"), ""); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const recordPayment = useMutation({
    mutationFn: () => procurementApi.recordPayment(id, {
      payment_date: payForm.payment_date,
      amount: parseFloat(payForm.amount),
      method: payForm.method,
      reference: payForm.reference || undefined,
      notes: payForm.notes || undefined,
    }),
    onSuccess: () => {
      invalidate();
      setPayOpen(false);
      setPayForm({ payment_date: "", amount: "", method: "bank", reference: "", notes: "" });
      toast("success", tx("Payment recorded"), "");
    },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  const createEval = useMutation({
    mutationFn: () => procurementApi.createEvaluation({
      supplier_id: po!.supplier_id,
      po_id: id,
      ...evalForm,
      on_time_delivery_score: parseFloat(evalForm.on_time_delivery_score),
      quality_score: parseFloat(evalForm.quality_score),
      price_competitiveness_score: parseFloat(evalForm.price_competitiveness_score),
      responsiveness_score: parseFloat(evalForm.responsiveness_score),
    }),
    onSuccess: () => { setEvalOpen(false); toast("success", tx("Evaluation saved"), ""); },
    onError: (e) => toast("error", tx("Failed"), extractApiError(e)),
  });

  if (isLoading) return <div className="flex justify-center py-24"><div className="h-8 w-8 animate-spin rounded-full border-4 border-indigo-600 border-t-transparent" /></div>;
  if (!po) return <div className="text-center py-16 text-gray-500">{tx("PO not found.")}</div>;

  const isDraft = po.status === "DRAFT";
  const isApproved = po.status === "APPROVED";
  const isOrdered = po.status === "ORDERED";
  const isPartial = po.status === "PARTIALLY_RECEIVED";
  const isReceived = po.status === "RECEIVED";
  const canReceive = isOrdered || isPartial;
  const canPay = po.status !== "CANCELLED" && po.payment_status !== "paid";

  const payStatusVariant = (s: string) =>
    s === "paid" ? "green" : s === "partially_paid" ? "blue" : "blue";
  const payMethodColor = (m: string) =>
    m === "mpesa" ? "text-green-700 font-semibold" : "text-gray-700";

  const openGRN = () => {
    setGrnLines(po.lines.map((l) => ({
      po_line_id: l.id,
      material_id: l.material_id ?? "",
      material_name: l.material_name ?? l.description ?? "—",
      ordered_quantity: l.ordered_quantity,
      unit: l.unit,
      received_quantity: String(l.pending_quantity),
      accepted_quantity: String(l.pending_quantity),
      accepted_volume_m3: "",
      rejected_quantity: "0",
      lot_number: "",
      expiry_date: "",
    })));
    setGrnOpen(true);
  };

  return (
    <div className="space-y-6">
      <ToastContainer toasts={toasts} onDismiss={dismiss} />

      {/* Header */}
      <div className="rounded-xl border border-gray-200 bg-white p-6 shadow-sm">
        <div className="flex items-start justify-between flex-wrap gap-4">
          <div>
            <button className="text-sm text-indigo-600 hover:underline mb-2 block" onClick={() => router.push("/dashboard/procurement/orders")}>
              {tx("← Back to Purchase Orders")}
            </button>
            <h1 className="text-2xl font-bold text-gray-900 font-mono">{po.po_no}</h1>
            <p className="text-sm text-gray-500 mt-1">
              {po.supplier_name}
              {po.pr_no && tx(" · PR: {pr_no}", { pr_no: po.pr_no })}
              {` · ${po.currency}`}
              {po.payment_terms && ` · ${po.payment_terms}`}
            </p>
            <p className="text-xs text-gray-400 mt-1">
              {tx("Order date:")} {new Date(po.order_date).toLocaleDateString()} {tx("· Expected delivery:")} <span className={(po.days_until_delivery ?? 0) < 0 ? "text-red-600 font-semibold" : ""}>{new Date(po.expected_delivery_date).toLocaleDateString()}</span>
              {po.days_until_delivery != null && (
                <span className="ml-1">
                  {po.days_until_delivery < 0 ? tx("({days_until_delivery}d overdue)", { days_until_delivery: Math.abs(po.days_until_delivery) }) : tx("(in {days_until_delivery}d)", { days_until_delivery: po.days_until_delivery })}
                </span>
              )}
            </p>
          </div>
          <div className="flex flex-col items-end gap-3">
            <div className="flex items-center gap-2">
              <Badge label={po.status.replace(/_/g, " ")} variant={statusVariant(po.status)} />
              <Badge
                label={tx("Payment: {payment_status}", { payment_status: po.payment_status.replace(/_/g, " ") })}
                variant={payStatusVariant(po.payment_status)}
              />
            </div>
            <div className="flex gap-2 flex-wrap justify-end">
              {isDraft && <Button onClick={() => approvePO.mutate()} loading={approvePO.isPending}>{tx("Approve")}</Button>}
              {isApproved && <Button onClick={() => markOrdered.mutate()} loading={markOrdered.isPending}>{tx("Mark as Ordered")}</Button>}
              {canReceive && <Button onClick={openGRN}>{tx("Record Receipt")}</Button>}
              {canPay && (
                <Button variant="secondary" onClick={() => {
                  setPayForm((f) => ({ ...f, amount: String(po.total_value ?? ""), payment_date: new Date().toISOString().split("T")[0] }));
                  setPayOpen(true);
                }}>{tx("Record Payment")}</Button>
              )}
              {isReceived && <Button variant="secondary" onClick={() => setEvalOpen(true)}>{tx("Evaluate Supplier")}</Button>}
              {!shipment && (isOrdered || isPartial) && (
                <Button variant="secondary" onClick={() => setShipOpen(true)}>{tx("Link Shipment")}</Button>
              )}
              {(isDraft || isApproved || isOrdered) && (
                <Button variant="secondary" onClick={() => cancelPO.mutate()} loading={cancelPO.isPending}>{tx("Cancel")}</Button>
              )}
            </div>
          </div>
        </div>

        {/* Value summary */}
        <div className="mt-4 grid grid-cols-4 gap-4 pt-4 border-t border-gray-100">
          <div>
            <p className="text-xs text-gray-500">{tx("Total Value")}</p>
            <p className="text-xl font-bold">
              {po.total_value != null ? Number(po.total_value).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "—"} {po.currency}
            </p>
          </div>
          <div>
            <p className="text-xs text-gray-500">{tx("Paid")}</p>
            <p className={`text-xl font-bold ${po.payment_status === "paid" ? "text-green-600" : "text-gray-900"}`}>
              {po.paid_amount != null ? Number(po.paid_amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : "0.00"} {po.currency}
            </p>
            {po.mpesa_reference && (
              <p className="text-xs text-gray-400 mt-0.5">{tx("M-Pesa:")} {po.mpesa_reference}</p>
            )}
          </div>
          <div>
            <p className="text-xs text-gray-500">{tx("Lines")}</p>
            <p className="text-xl font-bold">{po.lines.length}</p>
          </div>
          <div>
            <p className="text-xs text-gray-500">{tx("Receipts")}</p>
            <p className="text-xl font-bold">{grns.length}</p>
          </div>
        </div>
      </div>

      {/* Shipment card */}
      {shipment && (
        <div className="rounded-xl border border-blue-200 bg-blue-50 p-4">
          <div className="flex items-start justify-between flex-wrap gap-2">
            <div>
              <p className="text-sm font-semibold text-blue-800 mb-1">{tx("Import Shipment:")} {shipment.shipment_no}</p>
              <div className="text-xs text-blue-700 space-y-0.5">
                {shipment.vessel_name && <p>{tx("Vessel:")} {shipment.vessel_name}</p>}
                {shipment.bl_number && <p>B/L: {shipment.bl_number}</p>}
                {shipment.port_of_loading && <p>{shipment.port_of_loading} → {shipment.port_of_discharge}</p>}
                {shipment.eta && <p>ETA: {new Date(shipment.eta).toLocaleDateString()}</p>}
                {shipment.ata && <p>ATA: {new Date(shipment.ata).toLocaleDateString()}</p>}
                {shipment.customs_ref && <p>{tx("Customs ref:")} {shipment.customs_ref}</p>}
              </div>
            </div>
            <div className="text-right">
              <Badge label={shipment.status.replace(/_/g, " ")} variant="blue" />
              {shipment.total_landed_cost > 0 && (
                <p className="text-xs text-blue-700 mt-1">
                  {tx("Landed cost:")} {Number(shipment.total_landed_cost).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}
                </p>
              )}
            </div>
          </div>
        </div>
      )}

      {/* PO Lines */}
      <div>
        <h2 className="text-lg font-semibold text-gray-800 mb-3">{tx("Order Lines")}</h2>
        <Table
          keyField="id"
          data={po.lines}
          emptyMessage="No lines."
          columns={[
            { header: "#", accessor: "line_no", className: "w-10 text-gray-400 text-xs" },
            {
              header: tx("Material / Item"),
              accessor: (l) => (
                <span>
                  {l.material_code && <span className="font-mono text-xs text-gray-400 mr-1">{l.material_code}</span>}
                  {l.material_name || l.product_name || l.description || "—"}
                </span>
              ),
            },
            { header: tx("Ordered"), accessor: (l) => `${Number(l.ordered_quantity).toFixed(3)} ${l.unit}` },
            { header: tx("Received"), accessor: (l) => <span className={l.received_quantity >= l.ordered_quantity ? "text-green-600 font-medium" : ""}>{Number(l.received_quantity).toFixed(3)}</span> },
            { header: tx("Pending"), accessor: (l) => <span className={l.pending_quantity > 0 ? "text-amber-600" : "text-gray-400"}>{Number(l.pending_quantity).toFixed(3)}</span> },
            { header: tx("Unit Price"), accessor: (l) => Number(l.unit_price).toFixed(4) },
            { header: tx("Tax %"), accessor: (l) => `${(Number(l.tax_rate) * 100).toFixed(1)}%` },
            { header: tx("Line Total"), accessor: (l) => Number(l.line_total).toLocaleString(undefined, { minimumFractionDigits: 2 }) },
          ]}
        />
      </div>

      {/* GRNs */}
      {grns.length > 0 && (
        <div>
          <h2 className="text-lg font-semibold text-gray-800 mb-3">{tx("Goods Receipts")}</h2>
          <Table
            keyField="id"
            data={grns}
            emptyMessage=""
            columns={[
              { header: tx("GRN No"), accessor: (g) => <span className="font-mono text-xs font-medium">{g.grn_no}</span> },
              { header: tx("Received Date"), accessor: (g) => new Date(g.received_date).toLocaleDateString() },
              { header: tx("Warehouse"), accessor: (g) => g.warehouse_name ?? "—" },
              { header: tx("Status"), accessor: (g) => <Badge label={g.status} variant={g.status === "POSTED" ? "green" : "blue"} /> },
              {
                header: "",
                accessor: (g) => g.status === "DRAFT"
                  ? hasPermission("finance.post")
                    ? <Button onClick={() => postGRN.mutate(g.id)} loading={postGRN.isPending}>{tx("Post stock and valuation")}</Button>
                    : <span className="text-xs text-amber-700">{tx("Finance valuation permission required")}</span>
                  : g.valuation_status === "POSTED" || g.valuation_status === "NOT_REQUIRED"
                    ? <span className="text-xs text-green-700">{tx("Stock and valuation posted")}</span>
                    : hasPermission("finance.post")
                      ? <Button onClick={() => postGRNValuation.mutate(g.id)} loading={postGRNValuation.isPending}>{tx("Post inventory valuation")}</Button>
                      : <span className="text-xs text-amber-700">{tx("Awaiting finance valuation")}</span>,
              },
            ]}
          />
        </div>
      )}

      {/* Payment History */}
      {payments.length > 0 && (
        <div>
          <h2 className="text-lg font-semibold text-gray-800 mb-3">{tx("Payment History")}</h2>
          <Table
            keyField="id"
            data={payments as SupplierPayment[]}
            emptyMessage=""
            columns={[
              { header: tx("Date"), accessor: (p) => new Date(p.payment_date).toLocaleDateString() },
              {
                header: tx("Method"),
                accessor: (p) => (
                  <span className={payMethodColor(p.method)}>
                    {p.method.toUpperCase()}
                  </span>
                ),
              },
              { header: tx("Amount"), accessor: (p) => `${Number(p.amount).toLocaleString(undefined, { minimumFractionDigits: 2 })}` },
              { header: tx("Reference"), accessor: (p) => p.reference || "—" },
              { header: tx("Notes"), accessor: (p) => p.notes || "—" },
            ]}
          />
        </div>
      )}

      {/* Record Payment Modal */}
      <Modal open={payOpen} onClose={() => setPayOpen(false)} title={tx("Record Supplier Payment")}>
        <form onSubmit={(e) => { e.preventDefault(); recordPayment.mutate(); }} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("Payment Date *")} type="date" value={payForm.payment_date} onChange={(e) => setPayForm((f) => ({ ...f, payment_date: e.target.value }))} required />
            <Input label={tx("Amount ({currency}) *", { currency: po.currency })} type="number" step="0.01" value={payForm.amount} onChange={(e) => setPayForm((f) => ({ ...f, amount: e.target.value }))} required />
          </div>
          <Select
            label={tx("Payment Method *")}
            options={[
              { value: "bank", label: tx("Bank Transfer") },
              { value: "cash", label: tx("Cash") },
              { value: "mpesa", label: tx("M-Pesa") },
            ]}
            value={payForm.method}
            onChange={(e) => setPayForm((f) => ({ ...f, method: e.target.value }))}
          />
          <Input
            label={payForm.method === "mpesa" ? tx("M-Pesa Receipt Number") : tx("Reference / Transaction ID")}
            value={payForm.reference}
            onChange={(e) => setPayForm((f) => ({ ...f, reference: e.target.value }))}
            placeholder={payForm.method === "mpesa" ? tx("e.g. RCK0X1234XYZ") : ""}
          />
          <Input label={tx("Notes")} value={payForm.notes} onChange={(e) => setPayForm((f) => ({ ...f, notes: e.target.value }))} />
          <div className="flex justify-end gap-3 pt-2">
            <Button variant="secondary" type="button" onClick={() => setPayOpen(false)}>{tx("Cancel")}</Button>
            <Button type="submit" loading={recordPayment.isPending} disabled={!payForm.payment_date || !payForm.amount}>
              {tx("Save Payment")}
            </Button>
          </div>
        </form>
      </Modal>

      {/* GRN Modal */}
      <Modal open={grnOpen} onClose={() => setGrnOpen(false)} title={tx("Record Goods Receipt")}>
        <form onSubmit={(e) => { e.preventDefault(); createGRN.mutate(); }} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("GRN No *")} value={grnForm.grn_no} onChange={(e) => setGrnForm((f) => ({ ...f, grn_no: e.target.value }))} placeholder={tx("e.g. GRN-2026-001")} required />
            <Input label={tx("Received Date *")} type="date" onChange={(e) => setGrnForm((f) => ({ ...f, received_date: e.target.value }))} required />
          </div>
          <Select
            label={tx("Warehouse *")}
            options={[{ value: "", label: tx("Select…") }, ...warehouses.map((w) => ({ value: w.id, label: w.name }))]}
            value={grnForm.warehouse_id}
            onChange={(e) => setGrnForm((f) => ({ ...f, warehouse_id: e.target.value }))}
          />

          <div>
            <p className="text-sm font-semibold text-gray-700 mb-2">{tx("Receipt Lines")}</p>
            <div className="mb-3 space-y-1">
              <ScanInput id="grn-scan" label={tx("Scan item code (adds 1 to its line)")} onScan={grnScan} />
              <ScanInput id="grn-lot" label={tx("Scan lot label (for the last scanned item)")} onScan={lotScan} />
              {scanMsg && <p role="status" className={`text-xs ${scanMsg.ok ? "text-emerald-700" : "text-red-700"}`}>{scanMsg.text}</p>}
            </div>
            <div className="space-y-3">
              {grnLines.map((l, i) => (
                <div key={i} className="rounded-lg border border-gray-200 p-3 space-y-2">
                  <p className="text-xs font-medium text-gray-600">{l.material_name} {tx("— Ordered:")} {l.ordered_quantity} {l.unit}</p>
                  <div className="grid grid-cols-2 md:grid-cols-4 gap-2">
                    <Input label={tx("Received Qty")} type="number" step="0.001" value={l.received_quantity}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, received_quantity: e.target.value, accepted_quantity: e.target.value } : r))} />
                    <Input label={tx("Accepted Qty")} type="number" step="0.001" value={l.accepted_quantity}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, accepted_quantity: e.target.value } : r))} />
                    <Input label={tx("Rejected Qty")} type="number" step="0.001" value={l.rejected_quantity}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, rejected_quantity: e.target.value } : r))} />
                    <Input label={tx("Accepted Volume (m³)")} type="number" min="0" step="any" value={l.accepted_volume_m3}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, accepted_volume_m3: e.target.value } : r))} />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <Input label={tx("Lot Number")} value={l.lot_number}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, lot_number: e.target.value } : r))} />
                    <Input label={tx("Expiry Date")} type="date" value={l.expiry_date}
                      onChange={(e) => setGrnLines((ls) => ls.map((r, idx) => idx === i ? { ...r, expiry_date: e.target.value } : r))} />
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="flex justify-end gap-3 pt-2">
            <Button variant="secondary" type="button" onClick={() => setGrnOpen(false)}>{tx("Cancel")}</Button>
            <Button type="submit" loading={createGRN.isPending} disabled={!grnForm.grn_no || !grnForm.received_date || !grnForm.warehouse_id}>{tx("Save Receipt")}</Button>
          </div>
        </form>
      </Modal>

      {/* Shipment Modal */}
      <Modal open={shipOpen} onClose={() => setShipOpen(false)} title={tx("Link Import Shipment")}>
        <form onSubmit={(e) => { e.preventDefault(); createShipment.mutate(); }} className="space-y-4">
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("Shipment No *")} value={shipForm.shipment_no} onChange={(e) => setShipForm((f) => ({ ...f, shipment_no: e.target.value }))} required />
            <Input label={tx("B/L Number")} value={shipForm.bl_number} onChange={(e) => setShipForm((f) => ({ ...f, bl_number: e.target.value }))} />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("Vessel Name")} value={shipForm.vessel_name} onChange={(e) => setShipForm((f) => ({ ...f, vessel_name: e.target.value }))} />
            <Input label="ETA" type="date" value={shipForm.eta} onChange={(e) => setShipForm((f) => ({ ...f, eta: e.target.value }))} />
          </div>
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("Port of Loading")} value={shipForm.port_of_loading} onChange={(e) => setShipForm((f) => ({ ...f, port_of_loading: e.target.value }))} />
            <Input label={tx("Port of Discharge")} value={shipForm.port_of_discharge} onChange={(e) => setShipForm((f) => ({ ...f, port_of_discharge: e.target.value }))} />
          </div>
          <Input label={tx("Customs Reference")} value={shipForm.customs_ref} onChange={(e) => setShipForm((f) => ({ ...f, customs_ref: e.target.value }))} />
          <p className="text-xs font-semibold text-gray-600">{tx("Landed Costs")}</p>
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("Freight")} type="number" step="0.01" value={shipForm.landed_cost_freight} onChange={(e) => setShipForm((f) => ({ ...f, landed_cost_freight: e.target.value }))} />
            <Input label={tx("Insurance")} type="number" step="0.01" value={shipForm.landed_cost_insurance} onChange={(e) => setShipForm((f) => ({ ...f, landed_cost_insurance: e.target.value }))} />
            <Input label={tx("Duties")} type="number" step="0.01" value={shipForm.landed_cost_duties} onChange={(e) => setShipForm((f) => ({ ...f, landed_cost_duties: e.target.value }))} />
            <Input label={tx("Other")} type="number" step="0.01" value={shipForm.landed_cost_other} onChange={(e) => setShipForm((f) => ({ ...f, landed_cost_other: e.target.value }))} />
          </div>
          <div className="flex justify-end gap-3 pt-2">
            <Button variant="secondary" type="button" onClick={() => setShipOpen(false)}>{tx("Cancel")}</Button>
            <Button type="submit" loading={createShipment.isPending} disabled={!shipForm.shipment_no}>{tx("Save Shipment")}</Button>
          </div>
        </form>
      </Modal>

      {/* Supplier Evaluation Modal */}
      <Modal open={evalOpen} onClose={() => setEvalOpen(false)} title={tx("Evaluate Supplier")}>
        <form onSubmit={(e) => { e.preventDefault(); createEval.mutate(); }} className="space-y-4">
          <p className="text-xs text-gray-500">{tx("Score each dimension 0–100")}</p>
          <Input label={tx("Evaluation Date *")} type="date" onChange={(e) => setEvalForm((f) => ({ ...f, evaluation_date: e.target.value }))} required />
          <div className="grid grid-cols-2 gap-4">
            <Input label={tx("On-Time Delivery")} type="number" min="0" max="100" value={evalForm.on_time_delivery_score} onChange={(e) => setEvalForm((f) => ({ ...f, on_time_delivery_score: e.target.value }))} />
            <Input label={tx("Quality")} type="number" min="0" max="100" value={evalForm.quality_score} onChange={(e) => setEvalForm((f) => ({ ...f, quality_score: e.target.value }))} />
            <Input label={tx("Price Competitiveness")} type="number" min="0" max="100" value={evalForm.price_competitiveness_score} onChange={(e) => setEvalForm((f) => ({ ...f, price_competitiveness_score: e.target.value }))} />
            <Input label={tx("Responsiveness")} type="number" min="0" max="100" value={evalForm.responsiveness_score} onChange={(e) => setEvalForm((f) => ({ ...f, responsiveness_score: e.target.value }))} />
          </div>
          <Input label={tx("Notes")} value={evalForm.notes} onChange={(e) => setEvalForm((f) => ({ ...f, notes: e.target.value }))} />
          <div className="flex justify-end gap-3 pt-2">
            <Button variant="secondary" type="button" onClick={() => setEvalOpen(false)}>{tx("Cancel")}</Button>
            <Button type="submit" loading={createEval.isPending}
              disabled={!evalForm.evaluation_date || !evalForm.on_time_delivery_score || !evalForm.quality_score || !evalForm.price_competitiveness_score || !evalForm.responsiveness_score}>
              {tx("Save Evaluation")}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
