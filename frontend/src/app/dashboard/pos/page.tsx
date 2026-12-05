"use client";

import dynamic from "next/dynamic";
import { ModuleWorkspace } from "@/components/workspace";
import { useState, useMemo, useEffect, useRef } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { posApi, POSTender, POSTenderMethod, fmtKES, printReceipt } from "@/lib/pos";
import { productsApi } from "@/lib/products";
import { warehousesApi } from "@/lib/warehouses";
import { Button } from "@/components/ui/Button";
import { BarcodeScanButton } from "@/components/BarcodeScanButton";
import { tx } from "@/lib/i18n/core";

interface CartProduct { id: string; name: string; sku?: string }

interface CartLine {
  product: CartProduct;
  qty: number;
  unit_price: number;
  discount_pct: number;
  tax_rate: number;
}

// ── Cart helpers ──────────────────────────────────────────────────────────────

function lineTotal(l: CartLine) {
  return l.qty * l.unit_price * (1 - l.discount_pct / 100) * (1 + l.tax_rate / 100);
}

function cartTotals(cart: CartLine[]) {
  const subtotal = cart.reduce((s, l) => s + l.qty * l.unit_price, 0);
  const disc     = cart.reduce((s, l) => s + l.qty * l.unit_price * (l.discount_pct / 100), 0);
  const tax      = cart.reduce((s, l) => s + l.qty * l.unit_price * (1 - l.discount_pct / 100) * (l.tax_rate / 100), 0);
  return { subtotal, disc, tax, total: subtotal - disc + tax };
}

// ── Open session modal ────────────────────────────────────────────────────────

function OpenSessionModal({ onClose, onOpen }: { onClose: () => void; onOpen: () => void }) {
  const [float, setFloat] = useState("0");
  const [register, setRegister] = useState("REGISTER-1");
  const [warehouse, setWarehouse] = useState("");
  const { data: warehouses = [] } = useQuery({ queryKey: ["warehouses-pos"], queryFn: () => warehousesApi.list(0, 200) });
  const mut = useMutation({
    mutationFn: () => posApi.openSession(register, parseFloat(float) || 0, warehouse),
    onSuccess: () => { onOpen(); onClose(); },
  });
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-80 p-6 space-y-4">
        <h2 className="text-lg font-bold">{tx("Open Register")}</h2>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Register ID")}</label>
          <input className="w-full border rounded px-3 py-2 text-sm mt-1" value={register}
            onChange={e => setRegister(e.target.value)} />
        </div>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Opening Float (KES)")}</label>
          <input type="number" min={0} className="w-full border rounded px-3 py-2 text-sm mt-1" value={float}
            onChange={e => setFloat(e.target.value)} />
        </div>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Stock warehouse")}</label>
          <select className="w-full border rounded px-3 py-2 text-sm mt-1" value={warehouse}
            onChange={e => setWarehouse(e.target.value)}>
            <option value="">{tx("No stock movement")}</option>
            {warehouses.map(w => <option key={w.id} value={w.id}>{w.code} · {w.name}</option>)}
          </select>
        </div>
        <div className="flex gap-2 justify-end">
          <Button variant="secondary" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => mut.mutate()} disabled={mut.isPending}>
            {mut.isPending ? tx("Opening…") : tx("Open")}
          </Button>
        </div>
        {mut.isError && <p className="text-xs text-red-600">{(mut.error as Error).message}</p>}
      </div>
    </div>
  );
}

// ── Close session modal ───────────────────────────────────────────────────────

function CloseSessionModal({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [cash, setCash] = useState("0");
  const [mpesa, setMpesa] = useState("");
  const [card, setCard] = useState("");
  const [notes, setNotes] = useState("");
  const num = (v: string) => (v.trim() === "" ? undefined : parseFloat(v) || 0);
  const mut = useMutation({
    mutationFn: () => posApi.closeSession(sessionId, parseFloat(cash) || 0, notes || undefined, num(mpesa), num(card)),
    onSuccess: () => { for (const k of ["pos-session", "pos-sessions", "pos-reports"]) qc.invalidateQueries({ queryKey: [k] }); onClose(); },
  });
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-80 p-6 space-y-4">
        <h2 className="text-lg font-bold">{tx("Close Register")}</h2>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Actual Cash in Drawer (KES)")}</label>
          <input type="number" min={0} step={0.01} className="w-full border rounded px-3 py-2 text-sm mt-1" value={cash}
            onChange={e => setCash(e.target.value)} />
        </div>
        <div className="grid grid-cols-2 gap-2">
          <label className="text-sm font-medium text-gray-700">{tx("M-Pesa counted (KES)")}
            <input type="number" min={0} step={0.01} className="w-full border rounded px-3 py-2 text-sm mt-1" value={mpesa}
              onChange={e => setMpesa(e.target.value)} />
          </label>
          <label className="text-sm font-medium text-gray-700">{tx("Card slips counted (KES)")}
            <input type="number" min={0} step={0.01} className="w-full border rounded px-3 py-2 text-sm mt-1" value={card}
              onChange={e => setCard(e.target.value)} />
          </label>
        </div>
        <p className="text-xs text-gray-500">{tx("Blind count: enter what you counted. The system works out the expected amounts and any difference.")}</p>
        <div>
          <label className="text-sm font-medium text-gray-700">{tx("Notes")}</label>
          <textarea className="w-full border rounded px-3 py-2 text-sm mt-1" rows={2} value={notes}
            onChange={e => setNotes(e.target.value)} />
        </div>
        <div className="flex gap-2 justify-end">
          <Button variant="secondary" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => mut.mutate()} disabled={mut.isPending} className="bg-red-600 hover:bg-red-700">
            {mut.isPending ? tx("Closing…") : tx("Close Register")}
          </Button>
        </div>
        {mut.isError && <p className="text-xs text-red-600">{(mut.error as Error).message}</p>}
      </div>
    </div>
  );
}

// ── Cash drop / paid-out (M56.S02.T002) ───────────────────────────────────────

function CashMovementModal({ sessionId, onClose }: { sessionId: string; onClose: () => void }) {
  const [kind, setKind] = useState<"DROP" | "PAYOUT">("DROP");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const mut = useMutation({
    mutationFn: () => posApi.cashMovement(sessionId, kind, parseFloat(amount) || 0, reason || undefined),
    onSuccess: onClose,
  });
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-80 p-6 space-y-4">
        <h2 className="text-lg font-bold">{tx("Cash out of the drawer")}</h2>
        <select aria-label={tx("Kind")} value={kind} onChange={e => setKind(e.target.value as "DROP" | "PAYOUT")}
          className="w-full border rounded px-3 py-2 text-sm">
          <option value="DROP">{tx("Cash drop to the safe")}</option>
          <option value="PAYOUT">{tx("Paid-out (petty expense)")}</option>
        </select>
        <input type="number" min={0} step={0.01} aria-label={tx("Amount")} placeholder={tx("Amount")} value={amount}
          onChange={e => setAmount(e.target.value)} className="w-full border rounded px-3 py-2 text-sm" />
        <input aria-label={tx("Reason")} placeholder={tx("Reason")} value={reason} maxLength={200}
          onChange={e => setReason(e.target.value)} className="w-full border rounded px-3 py-2 text-sm" />
        <div className="flex gap-2 justify-end">
          <Button variant="secondary" onClick={onClose}>{tx("Cancel")}</Button>
          <Button onClick={() => mut.mutate()} disabled={mut.isPending || !(parseFloat(amount) > 0)}>{tx("Record")}</Button>
        </div>
        {mut.isError && <p className="text-xs text-red-600">{(mut.error as Error).message}</p>}
      </div>
    </div>
  );
}

// ── Payment modal (split tenders; M-Pesa by STK push) ────────────────────────

interface TenderRow { method: POSTenderMethod; amount: string; reference: string; phone: string; txId?: string; status?: string }

function PaymentModal({ total, busy, error, onPay, onClose }: {
  total: number;
  busy: boolean;
  error: string;
  onPay: (payments: POSTender[]) => void;
  onClose: () => void;
}) {
  const [rows, setRows] = useState<TenderRow[]>([{ method: "CASH", amount: String(total), reference: "", phone: "" }]);
  const [stkError, setStkError] = useState("");
  const paid = rows.reduce((s, r) => s + (parseFloat(r.amount) || 0), 0);
  const change = Math.round((paid - total) * 100) / 100;
  const pending = rows.some(r => r.method === "MPESA" && r.status !== "SUCCESS");
  const set = (i: number, patch: Partial<TenderRow>) => setRows(prev => prev.map((r, k) => k === i ? { ...r, ...patch } : r));

  // Poll STK pushes still waiting for the customer's PIN.
  useEffect(() => {
    const waiting = rows.map((r, i) => [r, i] as const).filter(([r]) => r.txId && r.status === "PENDING");
    if (!waiting.length) return;
    const t = setTimeout(async () => {
      for (const [r, i] of waiting) {
        try { const st = await posApi.mpesaStatus(r.txId!); set(i, { status: st.status, reference: st.receipt ?? "" }); }
        catch (e) { setStkError((e as Error).message); }
      }
    }, 3000);
    return () => clearTimeout(t);
  }, [rows]);

  const sendStk = async (i: number) => {
    setStkError("");
    try {
      const r = await posApi.stkPush(rows[i].phone, parseFloat(rows[i].amount) || 0);
      set(i, { txId: r.id, status: r.status });
    } catch (e) { setStkError((e as Error).message); }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
      <div className="bg-white rounded-2xl shadow-2xl w-[30rem] max-w-full p-6 space-y-4">
        <h2 className="text-lg font-bold">{tx("Payment")}</h2>
        <div className="text-center">
          <div className="text-xs text-gray-500">{tx("Amount Due")}</div>
          <div className="text-3xl font-bold text-gray-900">{fmtKES(total)}</div>
        </div>

        {rows.map((r, i) => (
          <div key={i} className="border rounded-lg p-2 space-y-2">
            <div className="flex gap-2 items-center">
              <select value={r.method} disabled={!!r.txId} aria-label={tx("Tender")}
                onChange={e => set(i, { method: e.target.value as POSTenderMethod, txId: undefined, status: undefined })}
                className="border rounded px-2 py-1.5 text-sm">
                {(["CASH", "MPESA", "CARD"] as POSTenderMethod[]).map(m => <option key={m} value={m}>{m}</option>)}
              </select>
              <input type="number" min={0} step={0.01} value={r.amount} disabled={!!r.txId} aria-label={tx("Amount")}
                onChange={e => set(i, { amount: e.target.value })} className="flex-1 border rounded px-2 py-1.5 text-sm" />
              {rows.length > 1 && !r.txId && (
                <button onClick={() => setRows(prev => prev.filter((_, k) => k !== i))} className="text-gray-400 hover:text-red-500 text-lg">×</button>
              )}
            </div>
            {r.method === "MPESA" && (
              <div className="flex gap-2 items-center">
                <input value={r.phone} disabled={!!r.txId} placeholder={tx("Customer phone 2547…")}
                  onChange={e => set(i, { phone: e.target.value })} className="flex-1 border rounded px-2 py-1.5 text-sm" />
                {!r.txId || r.status !== "PENDING" && r.status !== "SUCCESS"
                  ? <Button onClick={() => sendStk(i)} disabled={r.phone.length < 9}>{tx("Send STK push")}</Button>
                  : <span className={`text-xs font-medium ${r.status === "SUCCESS" ? "text-green-700" : "text-amber-700"}`}>
                      {r.status === "SUCCESS" ? `${tx("Paid")} ${r.reference}` : tx("Waiting for the customer…")}
                    </span>}
              </div>
            )}
            {r.method === "CARD" && (
              <input value={r.reference} placeholder={tx("Card slip reference")}
                onChange={e => set(i, { reference: e.target.value })} className="w-full border rounded px-2 py-1.5 text-sm" />
            )}
          </div>
        ))}
        <button onClick={() => setRows(prev => [...prev, { method: "MPESA", amount: String(Math.max(0, Math.round((total - paid) * 100) / 100)), reference: "", phone: "" }])}
          className="text-sm text-blue-600 hover:underline">{tx("+ Split payment")}</button>

        {change > 0 && (
          <div className="bg-green-50 rounded-lg p-3 text-center">
            <div className="text-xs text-green-600">{tx("Change")}</div>
            <div className="text-2xl font-bold text-green-700">{fmtKES(change)}</div>
          </div>
        )}
        {change < 0 && <p className="text-xs text-red-600">{tx("Remaining")}: {fmtKES(-change)}</p>}
        {(stkError || error) && <p className="text-xs text-red-600">{stkError || error}</p>}

        <div className="flex gap-2 justify-end">
          <Button variant="secondary" onClick={onClose}>{tx("Cancel")}</Button>
          <button
            disabled={busy || change < 0 || pending}
            onClick={() => onPay(rows.map(r => ({
              method: r.method, amount: parseFloat(r.amount) || 0,
              reference: r.reference || undefined, mpesa_transaction_id: r.txId,
            })))}
            className="px-4 py-2 bg-green-600 text-white rounded-lg font-semibold hover:bg-green-700 disabled:opacity-40">
            {tx("Complete Sale")}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Main POS terminal ─────────────────────────────────────────────────────────

function POSTerminalTab() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [cart, setCart] = useState<CartLine[]>([]);
  const [showOpenSession, setShowOpenSession] = useState(false);
  const [showCloseSession, setShowCloseSession] = useState(false);
  const [showPayment, setShowPayment] = useState(false);
  const [lastSale, setLastSale] = useState<{ id: string; no: string; total: number; change: number } | null>(null);
  const [showCash, setShowCash] = useState(false);
  const [printError, setPrintError] = useState("");
  const [heldId, setHeldId] = useState<string | null>(null);
  const [showHeld, setShowHeld] = useState(false);
  const [showHelp, setShowHelp] = useState(false);
  const [scanError, setScanError] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);

  const { data: session, refetch: refetchSession } = useQuery({
    queryKey: ["pos-session"],
    queryFn: posApi.currentSession,
  });

  const { data: allProducts = [] } = useQuery({
    queryKey: ["products-all"],
    queryFn: () => productsApi.list(),
  });

  const { data: dash, refetch: refetchDash } = useQuery({
    queryKey: ["pos-dashboard"],
    queryFn: posApi.dashboard,
  });

  const filtered = useMemo(() => {
    if (!search) return allProducts.slice(0, 40);
    const q = search.toLowerCase();
    return allProducts.filter(p =>
      p.name.toLowerCase().includes(q) || p.sku?.toLowerCase().includes(q)
    ).slice(0, 40);
  }, [allProducts, search]);

  const totals = cartTotals(cart);

  const addToCart = (product: CartProduct, unit_price: number, tax_rate = 16) => {
    setCart(prev => {
      const existing = prev.find(l => l.product.id === product.id);
      if (existing) {
        return prev.map(l => l.product.id === product.id ? { ...l, qty: l.qty + 1 } : l);
      }
      return [...prev, { product, qty: 1, unit_price, discount_pct: 0, tax_rate }];
    });
  };

  // Barcode-first: a USB wedge scanner types the code and Enter; the camera button feeds the same path.
  const scanCode = async (code: string) => {
    const c = code.trim();
    if (!c) return;
    setScanError("");
    try {
      const hit = await posApi.scan(c);
      addToCart({ id: hit.product_id, name: hit.name, sku: hit.sku }, Number(hit.unit_price), Number(hit.tax_rate));
      setSearch("");
    } catch (e) {
      setScanError((e as Error).message);
    }
    searchRef.current?.focus();
  };

  const setDiscount = (productId: string, pct: number) =>
    setCart(prev => prev.map(l => l.product.id === productId ? { ...l, discount_pct: Math.min(100, Math.max(0, pct || 0)) } : l));

  const cartLines = () => cart.map(l => ({
    product_id: l.product.id, qty: l.qty, unit_price: l.unit_price, discount_pct: l.discount_pct, tax_rate: l.tax_rate,
  }));

  const { data: held = [], refetch: refetchHeld } = useQuery({
    queryKey: ["pos-held"], queryFn: posApi.listHeld, enabled: showHeld,
  });

  const holdMut = useMutation({
    mutationFn: async () => {
      const r = await posApi.holdSale(cartLines());
      if (heldId) await posApi.discardHeld(heldId);   // re-holding a resumed cart replaces the old hold
      return r;
    },
    onSuccess: () => { setCart([]); setHeldId(null); qc.invalidateQueries({ queryKey: ["pos-held"] }); },
  });

  const resumeHeld = (h: { id: string; lines: { product_id: string; product_name: string | null; product_sku: string | null; qty: number; unit_price: number; discount_pct: number; tax_rate: number }[] }) => {
    setCart(h.lines.map(l => ({
      product: { id: l.product_id, name: l.product_name ?? l.product_sku ?? l.product_id, sku: l.product_sku ?? undefined },
      qty: Number(l.qty), unit_price: Number(l.unit_price), discount_pct: Number(l.discount_pct), tax_rate: Number(l.tax_rate),
    })));
    setHeldId(h.id);
    setShowHeld(false);
  };

  const discardMut = useMutation({
    mutationFn: (id: string) => posApi.discardHeld(id),
    onSuccess: () => refetchHeld(),
  });

  const removeFromCart = (productId: string) =>
    setCart(prev => prev.filter(l => l.product.id !== productId));

  const updateQty = (productId: string, qty: number) => {
    if (qty <= 0) return removeFromCart(productId);
    setCart(prev => prev.map(l => l.product.id === productId ? { ...l, qty } : l));
  };

  const saleMut = useMutation({
    mutationFn: (payments: POSTender[]) =>
      posApi.createSale({ lines: cartLines(), payments, held_sale_id: heldId ?? undefined }),
    onSuccess: (sale) => {
      setLastSale({ id: sale.id, no: sale.sale_no, total: Number(sale.sale_total), change: Number(sale.change_given ?? 0) });
      setCart([]);
      setHeldId(null);
      setShowPayment(false);
      refetchSession();
      refetchDash();
    },
  });

  const hasSession = session && session.status === "OPEN";

  // Keyboard shortcuts (F1 help, F2 scan, F4 hold, F8 held carts, F9 pay, Esc close dialogs)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "F1") { e.preventDefault(); setShowHelp(true); }
      else if (e.key === "F2") { e.preventDefault(); searchRef.current?.focus(); }
      else if (e.key === "F4") { e.preventDefault(); if (hasSession && cart.length) holdMut.mutate(); }
      else if (e.key === "F8") { e.preventDefault(); if (hasSession) setShowHeld(true); }
      else if (e.key === "F9") { e.preventDefault(); if (hasSession && cart.length) setShowPayment(true); }
      else if (e.key === "Escape") { setShowHelp(false); setShowHeld(false); setShowPayment(false); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <div className="flex flex-col md:flex-row md:h-screen bg-gray-100 md:overflow-hidden">
      {/* Left: Product grid */}
      <div className="flex-1 flex flex-col md:overflow-hidden">
        {/* Top bar */}
        <div className="bg-white border-b px-4 py-3 flex items-center gap-3">
          <h1 className="text-lg font-bold text-gray-900">{tx("Point of Sale")}</h1>
          {hasSession ? (
            <span className="text-xs bg-green-100 text-green-700 px-2 py-0.5 rounded-full font-medium">
              {session.register_id} {tx("— OPEN")}
            </span>
          ) : (
            <span className="text-xs bg-red-100 text-red-700 px-2 py-0.5 rounded-full font-medium">{tx("NO OPEN SESSION")}</span>
          )}
          <div className="flex-1" />
          {dash && (
            <div className="text-xs text-gray-500">
              {tx("Today:")} <strong>{dash.today_sales_count} {tx("sales ·")} {fmtKES(dash.today_sales_total)}</strong>
            </div>
          )}
          <button onClick={() => setShowHelp(true)} title={tx("Keyboard shortcuts")}
            className="text-xs px-2 py-1.5 rounded border border-gray-200 text-gray-600 hover:bg-gray-50">?</button>
          {hasSession && (
            <button onClick={() => setShowCash(true)}
              className="text-xs px-3 py-1.5 rounded bg-gray-50 text-gray-700 border border-gray-200 hover:bg-gray-100">
              {tx("Cash drop / paid-out")}
            </button>
          )}
          {hasSession && (
            <button onClick={() => setShowHeld(true)}
              className="text-xs px-3 py-1.5 rounded bg-amber-50 text-amber-700 border border-amber-200 hover:bg-amber-100">
              {tx("Held carts")}
            </button>
          )}
          {hasSession ? (
            <button onClick={() => setShowCloseSession(true)}
              className="text-xs px-3 py-1.5 rounded bg-red-50 text-red-700 border border-red-200 hover:bg-red-100">
              {tx("Close Register")}
            </button>
          ) : (
            <button onClick={() => setShowOpenSession(true)}
              className="text-xs px-3 py-1.5 rounded bg-green-50 text-green-700 border border-green-200 hover:bg-green-100">
              {tx("Open Register")}
            </button>
          )}
        </div>

        {/* Search */}
        <div className="px-4 py-2 bg-white border-b">
          <div className="flex gap-2 items-center">
            <input
              ref={searchRef}
              className="w-full border rounded-lg px-4 py-2.5 text-sm"
              placeholder={tx("Scan a barcode or search by name or SKU…")}
              value={search}
              onChange={e => { setSearch(e.target.value); setScanError(""); }}
              onKeyDown={e => { if (e.key === "Enter" && hasSession) { e.preventDefault(); scanCode(search); } }}
              autoFocus
            />
            {hasSession && <BarcodeScanButton onScan={scanCode} label={tx("Camera")} />}
          </div>
          {scanError && <p className="text-xs text-red-600 mt-1">{scanError}</p>}
        </div>

        {/* Product grid */}
        <div className="flex-1 overflow-y-auto p-4">
          {!hasSession && (
            <div className="mb-4 bg-yellow-50 border border-yellow-200 rounded-lg p-3 text-sm text-yellow-700">
              {tx("Open a register session to start selling.")}
            </div>
          )}
          <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 gap-3">
            {filtered.map(p => (
              <button
                key={p.id}
                disabled={!hasSession}
                onClick={() => addToCart(p, p.selling_price ?? 0)}
                className="bg-white rounded-xl border p-3 text-left hover:shadow-md hover:border-blue-300 transition-all disabled:opacity-40 disabled:cursor-not-allowed active:scale-95"
              >
                <div className="text-xs text-gray-400 font-mono">{p.sku}</div>
                <div className="text-sm font-semibold text-gray-900 mt-0.5 line-clamp-2">{p.name}</div>
                <div className="text-base font-bold text-blue-600 mt-1">
                  {p.selling_price != null ? fmtKES(p.selling_price) : "—"}
                </div>
              </button>
            ))}
            {filtered.length === 0 && (
              <div className="col-span-5 p-8 text-center text-gray-400">{tx("No products match your search.")}</div>
            )}
          </div>
        </div>
      </div>

      {/* Right: Cart */}
      <div className="w-full md:w-80 bg-white border-t md:border-t-0 md:border-l flex flex-col shadow-lg">
        <div className="px-4 py-3 border-b">
          <h2 className="font-bold text-gray-900">{tx("Cart (")}{cart.length} {tx("items)")}</h2>
        </div>

        {/* Receipt success */}
        {lastSale && (
          <div className="mx-3 mt-3 bg-green-50 border border-green-200 rounded-lg p-3 text-sm">
            <div className="font-semibold text-green-700">{tx("Sale")} {lastSale.no} {tx("complete")}</div>
            <div className="text-green-600">{tx("Total:")} {fmtKES(lastSale.total)}</div>
            {lastSale.change > 0 && <div className="text-green-600">{tx("Change:")} {fmtKES(lastSale.change)}</div>}
            <div className="flex gap-3 mt-1">
              <button onClick={() => { setPrintError(""); printReceipt(lastSale.id).catch(e => setPrintError((e as Error).message)); }}
                className="text-xs text-green-700 font-semibold hover:underline">{tx("Print receipt")}</button>
              <button onClick={() => setLastSale(null)} className="text-xs text-green-500 hover:underline">{tx("Dismiss")}</button>
            </div>
            {printError && <div className="text-xs text-red-600 mt-1">{printError}</div>}
          </div>
        )}

        {/* Cart items */}
        <div className="flex-1 overflow-y-auto py-2">
          {cart.length === 0 ? (
            <div className="p-6 text-center text-gray-400 text-sm">{tx("Cart is empty. Tap products to add.")}</div>
          ) : cart.map(l => (
            <div key={l.product.id} className="px-4 py-2 border-b hover:bg-gray-50">
              <div className="flex justify-between items-start">
                <div className="flex-1 min-w-0">
                  <div className="text-sm font-medium text-gray-900 truncate">{l.product.name}</div>
                  <div className="text-xs text-gray-400">{fmtKES(l.unit_price)} {tx("each")}</div>
                </div>
                <button onClick={() => removeFromCart(l.product.id)}
                  className="text-gray-300 hover:text-red-400 ml-2 text-lg leading-none">×</button>
              </div>
              <div className="flex items-center gap-2 mt-1.5">
                <button onClick={() => updateQty(l.product.id, l.qty - 1)}
                  className="w-7 h-7 rounded-full border text-gray-600 hover:bg-gray-100 font-bold flex items-center justify-center">−</button>
                <span className="text-sm font-semibold w-8 text-center">{l.qty}</span>
                <button onClick={() => updateQty(l.product.id, l.qty + 1)}
                  className="w-7 h-7 rounded-full border text-gray-600 hover:bg-gray-100 font-bold flex items-center justify-center">+</button>
                <label className="text-xs text-gray-500 flex items-center gap-1">
                  {tx("Disc %")}
                  <input type="number" min={0} max={100} step={0.5} value={l.discount_pct}
                    onChange={e => setDiscount(l.product.id, parseFloat(e.target.value))}
                    className="w-14 border rounded px-1 py-0.5 text-xs" />
                </label>
                <span className="ml-auto text-sm font-bold text-gray-900">{fmtKES(lineTotal(l))}</span>
              </div>
            </div>
          ))}
        </div>

        {/* Totals */}
        <div className="border-t px-4 py-3 space-y-1.5 text-sm">
          <div className="flex justify-between text-gray-600">
            <span>{tx("Subtotal")}</span><span>{fmtKES(totals.subtotal)}</span>
          </div>
          {totals.disc > 0 && (
            <div className="flex justify-between text-gray-600">
              <span>{tx("Discount")}</span><span>-{fmtKES(totals.disc)}</span>
            </div>
          )}
          <div className="flex justify-between text-gray-600">
            <span>{tx("Tax (VAT)")}</span><span>{fmtKES(totals.tax)}</span>
          </div>
          <div className="flex justify-between font-bold text-lg text-gray-900 border-t pt-2">
            <span>{tx("Total")}</span><span>{fmtKES(totals.total)}</span>
          </div>
        </div>

        {/* Action buttons */}
        <div className="px-4 pb-4 space-y-2">
          <button
            disabled={!hasSession || cart.length === 0 || saleMut.isPending}
            onClick={() => setShowPayment(true)}
            className="w-full py-3 bg-blue-600 text-white rounded-xl font-bold text-base hover:bg-blue-700 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {saleMut.isPending ? tx("Processing…") : tx("Pay Now")}
          </button>
          <div className="flex gap-2">
            <button onClick={() => holdMut.mutate()} disabled={!hasSession || cart.length === 0 || holdMut.isPending}
              className="flex-1 py-2 bg-amber-50 text-amber-700 border border-amber-200 rounded-xl text-sm hover:bg-amber-100 disabled:opacity-40">
              {tx("Hold")}
            </button>
            <button onClick={() => { setCart([]); setHeldId(null); }} disabled={cart.length === 0}
              className="flex-1 py-2 bg-gray-100 text-gray-600 rounded-xl text-sm hover:bg-gray-200 disabled:opacity-40">
              {tx("Clear Cart")}
            </button>
          </div>
          {[saleMut, holdMut].map((m, i) => m.isError && (
            <p key={i} className="text-xs text-red-600 text-center">{(m.error as Error).message}</p>
          ))}
        </div>
      </div>

      {/* Modals */}
      {showOpenSession && (
        <OpenSessionModal onClose={() => setShowOpenSession(false)} onOpen={() => refetchSession()} />
      )}
      {showCash && hasSession && <CashMovementModal sessionId={session.id} onClose={() => setShowCash(false)} />}
      {showCloseSession && hasSession && (
        <CloseSessionModal sessionId={session.id} onClose={() => setShowCloseSession(false)} />
      )}
      {showPayment && (
        <PaymentModal total={Math.round(totals.total * 100) / 100} busy={saleMut.isPending}
          error={saleMut.isError ? (saleMut.error as Error).message : ""}
          onPay={p => saleMut.mutate(p)} onClose={() => setShowPayment(false)} />
      )}
      {showHeld && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40">
          <div className="bg-white rounded-2xl shadow-2xl w-[28rem] max-w-full p-6 space-y-3">
            <h2 className="text-lg font-bold">{tx("Held carts")}</h2>
            {held.length === 0 && <p className="text-sm text-gray-400">{tx("No held carts on this register.")}</p>}
            {held.map(h => (
              <div key={h.id} className="flex items-center gap-2 border rounded-lg px-3 py-2 text-sm">
                <div className="flex-1">
                  <div className="font-mono text-xs text-gray-500">{h.sale_no}</div>
                  <div>{h.lines.length} {tx("lines")} · {fmtKES(Number(h.sale_total))}</div>
                </div>
                <Button onClick={() => resumeHeld(h)} disabled={cart.length > 0}>{tx("Resume")}</Button>
                <Button variant="secondary" onClick={() => discardMut.mutate(h.id)}>{tx("Discard")}</Button>
              </div>
            ))}
            {cart.length > 0 && held.length > 0 && <p className="text-xs text-amber-700">{tx("Hold or clear the current cart before resuming another.")}</p>}
            <div className="flex justify-end"><Button variant="secondary" onClick={() => setShowHeld(false)}>{tx("Close")}</Button></div>
          </div>
        </div>
      )}
      {showHelp && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40" onClick={() => setShowHelp(false)}>
          <div className="bg-white rounded-2xl shadow-2xl w-80 p-6 space-y-2 text-sm" onClick={e => e.stopPropagation()}>
            <h2 className="text-lg font-bold">{tx("Keyboard shortcuts")}</h2>
            {[["F1", tx("Show this help")], ["F2", tx("Focus the scan box")], ["Enter", tx("Add the scanned code")],
              ["F4", tx("Hold the cart")], ["F8", tx("Held carts")], ["F9", tx("Pay")], ["Esc", tx("Close dialogs")]].map(([k, d]) => (
              <div key={k} className="flex justify-between"><kbd className="font-mono bg-gray-100 rounded px-1.5">{k}</kbd><span>{d}</span></div>
            ))}
            <div className="flex justify-end pt-2"><Button variant="secondary" onClick={() => setShowHelp(false)}>{tx("Close")}</Button></div>
          </div>
        </div>
      )}
    </div>
  );
}

const POSSalesPage    = dynamic(() => import("@/app/dashboard/pos/sales/page"),    { ssr: false });
const POSSessionsPage = dynamic(() => import("@/app/dashboard/pos/sessions/page"), { ssr: false });

export default function POSPage() {
  const tabs = [
    { key: "pos",      label: tx("POS Terminal"), permission: "sales.view", content: <POSTerminalTab /> },
    { key: "sales",    label: tx("Sales"),        permission: "sales.view", content: <POSSalesPage /> },
    { key: "sessions", label: tx("Sessions"),     permission: "sales.view", content: <POSSessionsPage /> },
  ];
  return (
    <ModuleWorkspace
      title="POS"
      description={tx("Point of sale terminal, daily sales, session management")}
      permission="sales.view"
      tabs={tabs}
      defaultTab="pos"
    />
  );
}
