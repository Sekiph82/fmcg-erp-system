// Dealer screens (M60.G10): the dealer's inbox of its retailers' orders (accept / reject / deliver), its own stock and its own
// retail price list. Everything goes to the ERP dealer API with this Matrix session; the ERP only returns this dealer's own
// retailers and orders, and refuses a viewer role any change. Prices, floors and stock rules are decided by the ERP.
import { useEffect, useState } from "react";
import { Button } from "@vector-im/compound-web";
import { BASE_URL, getClient } from "./matrix";
import { t, useLang } from "./i18n";

const API = `${BASE_URL}/erp-api/api/v1/dealer-self`;
type Row = { id: string; order_no: string; status: string; retailer: string; total: number | null; currency: string; requested_delivery_date: string };
type Line = { id: string; product_id: string; sku: string; product_name: string; ordered_quantity: number; unit: string; unit_price: number | null; available: number };
type Detail = Row & { lines: Line[]; retailer_phone: string | null; delivery_address: string | null; decision_reason: string | null };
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
  const [view, setView] = useState<"inbox" | "stock" | "prices">("inbox");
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
  });
  useEffect(() => { const id = setTimeout(reload, view === "inbox" ? 0 : 300); return () => clearTimeout(id); }, [view, filter, search]);
  useEffect(() => { if (open) run(async () => setDetail(await call<Detail>(`orders/${open}`))); }, [open]);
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
        {detail.status === "PENDING" && <Button size="md" kind="primary" disabled={busy} onClick={() => act(detail.id, "accept")}>{t("dealer.accept")}</Button>}
        {["PENDING", "ACCEPTED"].includes(detail.status) && (<>
          <input aria-label={t("dealer.reason")} placeholder={t("dealer.reason")} maxLength={300} value={reason} onChange={(e) => setReason(e.target.value)} />
          <Button size="md" kind="secondary" disabled={busy} onClick={() => window.confirm(t("dealer.rejectAsk")) && act(detail.id, "reject", { reason: reason || null })}>{t("dealer.reject")}</Button></>)}
        {detail.status === "ACCEPTED" && <Button size="md" kind="primary" disabled={busy}
          onClick={() => act(detail.id, "deliver", { delivered: Object.keys(short).length ? Object.fromEntries(Object.entries(short).filter(([, v]) => v !== "")) : null })}>{t("dealer.deliver")}</Button>}
        <Button size="md" kind="secondary" onClick={() => { setDetail(undefined); reload(); }}>{t("login.back")}</Button>
      </div>
    </section>);

  return (
    <section className="panel orders">
      {err && <p role="alert" className="error">{err}</p>}
      {me && <span className="muted">{me.name}{me.tier && ` · ${me.tier}`} · {t("dealer.retailers")}: {me.retailers}</span>}
      <div role="tablist" className="stages">
        {(["inbox", "stock", "prices"] as const).map((v) => <button key={v} role="tab" aria-selected={view === v} className={view === v ? "link on" : "link"} onClick={() => setView(v)}>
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
      {view !== "inbox" && <input type="search" aria-label={t("orders.search")} placeholder={t("orders.search")} value={search} onChange={(e) => setSearch(e.target.value)} />}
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
