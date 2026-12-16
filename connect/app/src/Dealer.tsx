// Dealer screens (M60.G10, M-Pesa M60.G10b): the dealer's inbox of its retailers' orders (accept / reject / deliver), its own stock and its own
// retail price list, and its M-Pesa: own number and keys, receipts, payments waiting for review, what it owes POVU. Everything goes to the ERP dealer API with this Matrix session; the ERP only returns this dealer's own
// retailers and orders, and refuses a viewer role any change. Prices, floors and stock rules are decided by the ERP.
import { useEffect, useState } from "react";
import { Button } from "@vector-im/compound-web";
import { BASE_URL, getClient } from "./matrix";
import { t, useLang } from "./i18n";
import ShopsMap from "./ShopsMap";

const API = `${BASE_URL}/erp-api/api/v1/dealer-self`;
type Row = { id: string; order_no: string; status: string; retailer: string; total: number | null; currency: string; requested_delivery_date: string };
type Line = { id: string; product_id: string; sku: string; product_name: string; ordered_quantity: number; unit: string; unit_price: number | null; available: number };
type Pay = { id: string; status: string; match_status: string; receipt: string | null; amount: number | null; amount_requested: number | null; applied: number;
  channel: string; review_note: string | null; paid_at: string | null; order_id: string | null; bill_ref: string | null; order_no?: string | null; retailer?: string | null };
type Detail = Row & { lines: Line[]; retailer_phone: string | null; delivery_address: string | null; decision_reason: string | null;
  pay_code: string; payment_status: string; paid_amount: number; amount_due: number | null; payments: Pay[] };
type OrderRow = Row & { amount_due: number | null };
type Acct = { configured: boolean; ready: boolean; kind?: string; shortcode?: string; till_number?: string | null; account_rule?: string; environment?: string;
  credentials?: Record<string, boolean>; c2b_registered_at?: string | null; urls?: { stk_callback: string; c2b_validation: string; c2b_confirmation: string } | null };
type Statement = { received: Pay[]; received_total: number; unapplied_total: number;
  company: { outstanding: number; paid_total: number; on_account: number; invoices: { invoice_no: string; due_date: string; outstanding: number }[]; pay_to: { paybill: string | null; account: string } } };
type Shop = { customer_id: string; name: string; phone: string | null; city: string | null; territory: string | null; lat: number | null; lng: number | null };
const PAYABLE = ["PENDING", "ACCEPTED", "DELIVERED"];
type Stock = { product_id: string; sku: string; name: string; on_hand: number; reserved: number; available: number };
type Price = { product_id: string; sku: string; name: string; uom: string; price: number | null; rrp: number | null; price_floor: number | null; above_rrp: boolean };
type Me = { name: string; tier: string | null; retailers: number; pending_orders: number };

async function call<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch(`${API}/${path}`, {
    method, headers: { "Content-Type": "application/json", Authorization: `Bearer ${getClient()!.getAccessToken()}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : t("orders.failed"));
  return j as T;
}
const money = (cur: string, n: number | null) => (n === null ? "" : `${cur} ${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);

export default function Dealer({ open }: { open?: string }) {
  useLang();
  const [view, setView] = useState<"inbox" | "stock" | "prices" | "mpesa" | "shops">("inbox");
  const [shops, setShops] = useState<Shop[]>();
  const [acct, setAcct] = useState<Acct>();
  const [form, setForm] = useState({ kind: "paybill", shortcode: "", till_number: "", account_rule: "order_code", environment: "sandbox", consumer_key: "", consumer_secret: "", passkey: "" });
  const [stmt, setStmt] = useState<Statement>();
  const [review, setReview] = useState<Pay[]>();
  const [open2, setOpen2] = useState<OrderRow[]>([]);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [note, setNote] = useState<Record<string, string>>({});
  const [info, setInfo] = useState("");
  const [me, setMe] = useState<Me>();
  const [rows, setRows] = useState<Row[]>();
  const [filter, setFilter] = useState("PENDING");
  const [detail, setDetail] = useState<Detail>();
  const [stock, setStock] = useState<Stock[]>();
  const [prices, setPrices] = useState<Price[]>();
  const [search, setSearch] = useState("");
  const [edit, setEdit] = useState<Record<string, string>>({});
  const [short, setShort] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = async (work: () => Promise<void>) => {
    setBusy(true); setErr("");
    try { await work(); } catch (x) { setErr(x instanceof Error ? x.message : t("orders.failed")); }
    setBusy(false);
  };
  const reload = () => run(async () => {
    setMe(await call<Me>("me"));
    if (view === "inbox") setRows(await call<Row[]>(`orders?status=${filter}`));
    if (view === "stock") setStock(await call<Stock[]>(`stock?search=${encodeURIComponent(search)}`));
    if (view === "prices") setPrices((await call<{ items: Price[] }>(`prices?search=${encodeURIComponent(search)}`)).items);
    if (view === "mpesa") await loadMpesa();
    if (view === "shops") setShops(await call<Shop[]>("retailers"));
  });
  const loadMpesa = async () => {
    const a = await call<Acct>("mpesa-account");
    setAcct(a);
    if (a.configured) setForm((f) => ({ ...f, kind: a.kind ?? f.kind, shortcode: a.shortcode ?? "", till_number: a.till_number ?? "", account_rule: a.account_rule ?? f.account_rule, environment: a.environment ?? f.environment }));
    setStmt(await call<Statement>("statement"));
    setReview(await call<Pay[]>("payments/review"));
    setOpen2((await call<OrderRow[]>("orders")).filter((o) => PAYABLE.includes(o.status) && (o.amount_due ?? 0) > 0));
  };
  useEffect(() => { const id = setTimeout(reload, view === "inbox" ? 0 : 300); return () => clearTimeout(id); }, [view, filter, search]);
  useEffect(() => { if (open) run(async () => setDetail(await call<Detail>(`orders/${open}`))); }, [open]);
  const refresh = async (id: string) => setDetail(await call<Detail>(`orders/${id}`));
  const act = (id: string, what: "accept" | "reject" | "deliver", body: unknown = {}) => run(async () => {
    setDetail(await call<Detail>(`orders/${id}/${what}`, "POST", body)); setReason(""); setShort({});
  });

  if (detail) return (
    <section className="panel orders">
      {err && <p role="alert" className="error">{err}</p>}
      <div className="card">
        <h2>{detail.order_no}</h2>
        <span>{t("dealer.retailer")}: {detail.retailer}{detail.retailer_phone && ` · ${detail.retailer_phone}`}</span>
        {detail.delivery_address && <span className="muted">{detail.delivery_address}</span>}
        <span>{t("orders.status")}: {t(`dealer.status.${detail.status}` as "dealer.status.PENDING")} · {t("orders.delivery")}: {detail.requested_delivery_date}</span>
        {detail.decision_reason && <span className="muted">{detail.decision_reason}</span>}
        {detail.lines.map((l) => (
          <label key={l.id}>{l.product_name} ({l.sku}) × {l.ordered_quantity} {l.unit} {l.unit_price !== null && `· ${money(detail.currency, l.unit_price)}`}
            {detail.status === "PENDING" && <span className="muted">{t("dealer.inStock")}: {l.available}</span>}
            {detail.status === "ACCEPTED" && <input type="number" min={0} max={l.ordered_quantity} step={1} inputMode="numeric" aria-label={t("dealer.delivered")}
              placeholder={`${t("dealer.delivered")} (${l.ordered_quantity})`} value={short[l.id] ?? ""} onChange={(e) => setShort((s) => ({ ...s, [l.id]: e.target.value }))} />}
          </label>))}
        <strong>{t("orders.total")}: {money(detail.currency, detail.total)}</strong>
        <span>{t("dealer.mpesa")}: {t(`dealer.pay.${detail.payment_status}` as "dealer.pay.PAID")} · {t("dealer.payCode")}: <strong>{detail.pay_code}</strong></span>
        <span className="muted">{t("dealer.paidSoFar")}: {money(detail.currency, detail.paid_amount)} · {t("dealer.due")}: {money(detail.currency, detail.amount_due)}</span>
        {info && <p role="status">{info}</p>}
        {detail.payments.map((p) => (
          <span key={p.id} className="muted">{p.receipt ?? t(`dealer.payStatus.${p.status}` as "dealer.payStatus.PENDING")} · {money(detail.currency, p.amount ?? p.amount_requested)} · {t(`dealer.payStatus.${p.status}` as "dealer.payStatus.PENDING")}
            {p.status === "PENDING" && <button className="link" disabled={busy} onClick={() => run(async () => { await call(`payments/${p.id}/status`, "POST", {}); await refresh(detail.id); })}>{t("dealer.checkStatus")}</button>}</span>))}
        {["ACCEPTED", "DELIVERED"].includes(detail.status) && (detail.amount_due ?? 0) > 0 && <Button size="md" kind="secondary" disabled={busy}
          onClick={() => run(async () => { await call(`orders/${detail.id}/request-payment`, "POST", {}); setInfo(t("dealer.requestSent")); await refresh(detail.id); })}>{t("dealer.requestPay")}</Button>}
        {detail.status === "PENDING" && <Button size="md" kind="primary" disabled={busy} onClick={() => act(detail.id, "accept")}>{t("dealer.accept")}</Button>}
        {["PENDING", "ACCEPTED"].includes(detail.status) && (<>
          <input aria-label={t("dealer.reason")} placeholder={t("dealer.reason")} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
          <Button size="md" kind="secondary" disabled={busy} onClick={() => window.confirm(t("dealer.rejectAsk")) && act(detail.id, "reject", { reason: reason || null })}>{t("dealer.reject")}</Button></>)}
        {detail.status === "ACCEPTED" && <Button size="md" kind="primary" disabled={busy}
          onClick={() => act(detail.id, "deliver", { delivered: Object.keys(short).length ? Object.fromEntries(Object.entries(short).filter(([, v]) => v !== "")) : null })}>{t("dealer.deliver")}</Button>}
        <Button size="md" kind="secondary" onClick={() => { setDetail(undefined); setInfo(""); reload(); }}>{t("login.back")}</Button>
      </div>
    </section>);

  return (
    <section className="panel orders">
      {err && <p role="alert" className="error">{err}</p>}
      {me && <span className="muted">{me.name}{me.tier && ` · ${me.tier}`} · {t("dealer.retailers")}: {me.retailers}</span>}
      <div role="tablist" className="dealer-tabs">
        {(["inbox", "stock", "prices", "mpesa", "shops"] as const).map((v) => <button key={v} role="tab" aria-selected={view === v} className={view === v ? "link on" : "link"} onClick={() => { setView(v); setInfo(""); }}>
          {t(`dealer.${v}` as "dealer.inbox")}{v === "inbox" && me && me.pending_orders > 0 && ` (${me.pending_orders})`}</button>)}
      </div>
      {view === "inbox" && (<>
        <select aria-label={t("orders.status")} value={filter} onChange={(e) => setFilter(e.target.value)}>
          {["PENDING", "ACCEPTED", "DELIVERED", "REJECTED", "CANCELLED"].map((s) => <option key={s} value={s}>{t(`dealer.status.${s}` as "dealer.status.PENDING")}</option>)}</select>
        {rows === undefined ? <p className="muted">{t("chats.loading")}</p> : rows.length === 0 ? <p className="muted">{t("dealer.noOrders")}</p> : (
          <ul className="order-list">{rows.map((o) => (
            <li key={o.id}><button className="card order-row" onClick={() => run(async () => setDetail(await call<Detail>(`orders/${o.id}`)))}>
              <strong>{o.order_no}</strong><span>{o.retailer} · {o.requested_delivery_date}</span><span className="muted">{money(o.currency, o.total)}</span></button></li>))}</ul>)}
      </>)}
      {view === "shops" && (shops === undefined ? <p className="muted">{t("chats.loading")}</p> : (<>
        <ShopsMap pins={shops.filter((x) => x.lat !== null && x.lng !== null).map((x) => ({ id: x.customer_id, lat: x.lat!, lng: x.lng!, label: x.name }))} />
        <ul className="order-list">{shops.map((x) => <li key={x.customer_id} className="card"><strong>{x.name}</strong><span className="muted">{[x.city, x.territory, x.phone].filter(Boolean).join(" · ")}</span></li>)}</ul>
      </>))}
      {view === "mpesa" && (<>
        {acct && <p role="status" className="muted">{acct.ready ? t("dealer.mpesaReady") : t("dealer.mpesaNotReady")}</p>}
        {stmt && (
          <div className="card">
            <h2>{t("dealer.receipts")}</h2>
            <span className="muted">{t("dealer.receivedTotal")}: {money("KES", stmt.received_total)} · {t("dealer.unapplied")}: {money("KES", stmt.unapplied_total)}</span>
            {stmt.received.length === 0 ? <span className="muted">{t("dealer.noReceipts")}</span> : (
              <ul className="order-list">{stmt.received.slice(0, 20).map((p) => (
                <li key={p.id}><strong>{p.receipt}</strong>{" "}
                  <span className="muted">{[money("KES", p.amount), p.order_no, p.retailer, t(`dealer.match.${p.match_status}` as "dealer.match.MATCHED")].filter(Boolean).join(" · ")}</span></li>))}</ul>)}
          </div>)}
        {review && review.length > 0 && (
          <div className="card">
            <h2>{t("dealer.toReview")}</h2>
            {review.map((p) => (
              <div key={p.id} className="card">
                <strong>{p.receipt} · {money("KES", p.amount)}</strong>
                <span className="muted">{t(`dealer.match.${p.match_status}` as "dealer.match.MATCHED")}{p.review_note && ` · ${p.review_note}`}</span>
                {(p.amount ?? 0) - p.applied > 0 && (<>
                  <select aria-label={t("dealer.chooseOrder")} value={pick[p.id] ?? ""} onChange={(e) => setPick((m) => ({ ...m, [p.id]: e.target.value }))}>
                    <option value="">{t("dealer.chooseOrder")}</option>{open2.map((o) => <option key={o.id} value={o.id}>{o.order_no} · {o.retailer} · {money(o.currency, o.amount_due)}</option>)}</select>
                  <Button size="md" kind="secondary" disabled={busy || !pick[p.id]}
                    onClick={() => run(async () => { await call(`payments/${p.id}/assign`, "POST", { order_id: pick[p.id] }); await loadMpesa(); })}>{t("dealer.putOn")}</Button></>)}
                <input aria-label={t("dealer.note")} placeholder={t("dealer.note")} maxLength={200} value={note[p.id] ?? ""} onChange={(e) => setNote((m) => ({ ...m, [p.id]: e.target.value }))} />
                <Button size="md" kind="secondary" disabled={busy || (note[p.id] ?? "").trim().length < 3}
                  onClick={() => run(async () => { await call(`payments/${p.id}/resolve`, "POST", { note: note[p.id] }); await loadMpesa(); })}>{t("dealer.closeReview")}</Button>
              </div>))}
          </div>)}
        {stmt && (
          <div className="card">
            <h2>{t("dealer.payCompany")}</h2>
            <span>{t("dealer.payBill")}: <strong>{stmt.company.pay_to.paybill ?? "-"}</strong></span>
            <span>{t("dealer.payAccount")}: <strong>{stmt.company.pay_to.account}</strong></span>
            <span className="muted">{t("dealer.payHow")}</span>
            <span>{t("dealer.owed")}: {money("KES", stmt.company.outstanding)} · {t("dealer.onAccount")}: {money("KES", stmt.company.on_account)}</span>
            {stmt.company.invoices.length > 0 && <span className="muted">{t("dealer.invoices")}: {stmt.company.invoices.map((i) => `${i.invoice_no} ${money("KES", i.outstanding)}`).join(" · ")}</span>}
          </div>)}
        <form className="card" onSubmit={(e) => { e.preventDefault(); run(async () => {
          const out = await call<Acct>("mpesa-account", "PUT", { ...form, till_number: form.till_number || null, consumer_key: form.consumer_key || null,
            consumer_secret: form.consumer_secret || null, passkey: form.passkey || null });
          setAcct(out); setForm((f) => ({ ...f, consumer_key: "", consumer_secret: "", passkey: "" })); setInfo(t("dealer.saved")); }); }}>
          <h2>{t("dealer.myNumber")}</h2>
          <label>{t("dealer.kind")}<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
            <option value="paybill">{t("dealer.kind.paybill")}</option><option value="till">{t("dealer.kind.till")}</option></select></label>
          <label>{t("dealer.shortcode")}<input inputMode="numeric" pattern="[0-9]{5,8}" required value={form.shortcode} onChange={(e) => setForm({ ...form, shortcode: e.target.value })} /></label>
          {form.kind === "till" && <label>{t("dealer.tillNumber")}<input inputMode="numeric" pattern="[0-9]{5,8}" value={form.till_number} onChange={(e) => setForm({ ...form, till_number: e.target.value })} /></label>}
          <label>{t("dealer.rule")}<select value={form.account_rule} onChange={(e) => setForm({ ...form, account_rule: e.target.value })}>
            <option value="order_code">{t("dealer.rule.order_code")}</option><option value="retailer_code">{t("dealer.rule.retailer_code")}</option></select></label>
          <label>{t("dealer.env")}<select value={form.environment} onChange={(e) => setForm({ ...form, environment: e.target.value })}>
            <option value="sandbox">{t("dealer.env.sandbox")}</option><option value="production">{t("dealer.env.production")}</option></select></label>
          <label>{t("dealer.consumerKey")}<input type="password" autoComplete="off" value={form.consumer_key} onChange={(e) => setForm({ ...form, consumer_key: e.target.value })} /></label>
          <label>{t("dealer.consumerSecret")}<input type="password" autoComplete="off" value={form.consumer_secret} onChange={(e) => setForm({ ...form, consumer_secret: e.target.value })} /></label>
          <label>{t("dealer.passkey")}<input type="password" autoComplete="off" value={form.passkey} onChange={(e) => setForm({ ...form, passkey: e.target.value })} /></label>
          <span className="muted">{t("dealer.keepKeys")}</span>
          <Button size="md" kind="primary" type="submit" disabled={busy || !form.shortcode}>{t("dealer.saveNumber")}</Button>
          {acct?.ready && <Button size="md" kind="secondary" disabled={busy}
            onClick={() => run(async () => { setAcct(await call<Acct>("mpesa-account/register-c2b", "POST", {})); setInfo(t("dealer.registered")); })}>{t("dealer.register")}</Button>}
          {info && <p role="status">{info}</p>}
        </form>
      </>)}
      {view !== "inbox" && view !== "mpesa" && view !== "shops" && <input type="search" aria-label={t("orders.search")} placeholder={t("orders.search")} value={search} onChange={(e) => setSearch(e.target.value)} />}
      {view === "stock" && (stock === undefined ? <p className="muted">{t("chats.loading")}</p> : stock.length === 0 ? <p className="muted">{t("dealer.noStock")}</p> : (
        <ul className="order-list">{stock.map((s) => (
          <li key={s.product_id} className="card"><strong>{s.name}</strong>
            <span className="muted">{s.sku} · {t("dealer.onHand")}: {s.on_hand} · {t("dealer.reserved")}: {s.reserved} · {t("dealer.available")}: {s.available}</span>
            <label>{t("dealer.countedStock")}<input type="number" min={0} step={1} inputMode="numeric" value={edit[s.product_id] ?? ""} placeholder={String(s.on_hand)}
              onChange={(e) => setEdit((m) => ({ ...m, [s.product_id]: e.target.value }))} /></label>
            <Button size="md" kind="secondary" disabled={busy || (edit[s.product_id] ?? "") === ""}
              onClick={() => run(async () => { await call("stock/adjust", "POST", { product_id: s.product_id, new_quantity: edit[s.product_id] }); setEdit((m) => ({ ...m, [s.product_id]: "" })); setStock(await call<Stock[]>(`stock?search=${encodeURIComponent(search)}`)); })}>{t("dealer.saveStock")}</Button></li>))}</ul>))}
      {view === "prices" && (prices === undefined ? <p className="muted">{t("chats.loading")}</p> : (
        <ul className="order-list">{prices.map((p) => (
          <li key={p.product_id} className="card"><strong>{p.name}</strong>
            <span className="muted">{p.sku} · {p.uom}{p.rrp !== null && ` · ${t("dealer.rrp")} ${p.rrp}`}{p.price_floor !== null && ` · ${t("dealer.floor")} ${p.price_floor}`}</span>
            {p.above_rrp && <span role="status" className="muted">{t("dealer.aboveRrp")}</span>}
            <label>{t("dealer.myPrice")}<input type="number" min={0} step="0.01" inputMode="decimal" value={edit[p.product_id] ?? (p.price ?? "")}
              onChange={(e) => setEdit((m) => ({ ...m, [p.product_id]: e.target.value }))} /></label>
            <Button size="md" kind="secondary" disabled={busy || !edit[p.product_id]}
              onClick={() => run(async () => { await call(`prices/${p.product_id}`, "PUT", { price: edit[p.product_id] }); setEdit((m) => { const n = { ...m }; delete n[p.product_id]; return n; }); await reload(); })}>{t("dealer.savePrice")}</Button>
            {p.price !== null && <button className="link" disabled={busy} onClick={() => run(async () => { await call(`prices/${p.product_id}`, "DELETE"); await reload(); })}>{t("dealer.stopSelling")}</button>}</li>))}</ul>))}
    </section>
  );
}
