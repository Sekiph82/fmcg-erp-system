// Self-service ordering for customers/distributors signed in by phone (M54.S01.T002). Everything goes to the ERP partner portal API
// with this Matrix session (the ERP checks it with the homeserver): the ERP's catalogue and prices for this account, a server quote
// before submit, one order per cart even on double tap or retry (client_ref), the ERP's order number and status. No prices are
// computed here.
import { useEffect, useMemo, useState } from "react";
import { Button } from "@vector-im/compound-web";
import { BASE_URL, getClient } from "./matrix";
import { t, tCode, useLang } from "./i18n";
import VehicleMap from "./VehicleMap";

const API = `${BASE_URL}/erp-api/api/v1/portal-self`;
type Item = { product_id: string; sku: string; name: string; uom: string; unit_price: number | null };
type Quote = { currency: string; payment_method: string; total: number | null;
  lines: { product_id: string; name: string; sku: string; quantity: number; uom: string; unit_price: number | null; line_total: number | null }[] };
type Detail = Order & { tracking: { stage: string; stages: string[]; eta_date: string | null; delivered_at: string | null;
  eta: string | null; stops_before: number | null; vehicle_position?: { lat: number; lng: number; at: string } | null };
  lines: { product_id: string; product_name: string; sku: string; ordered_quantity: number; unit: string; unit_price: number | null }[];
  invoices: { id: string; invoice_no: string; status: string; total_amount: number | null }[];
  // an order of the shop's dealer (M60.G10b): paid into the dealer's own M-Pesa number
  supplied_by?: string; pay_code?: string; payment_status?: string; paid_amount?: number; amount_due?: number | null;
  payments?: { id: string; status: string; receipt: string | null; amount: number | null; amount_requested: number | null }[] };
type Order = { id: string; order_no: string; order_date: string; requested_delivery_date: string; status: string; currency: string; total: number | null };

async function call<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(`${API}/${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${getClient()!.getAccessToken()}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : t("orders.failed"));
  return j as T;
}
const money = (cur: string, n: number | null) => (n === null ? "" : `${cur} ${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const status = (s: string) => s.split(".").pop()!;
const tomorrow = () => new Date(Date.now() + 86400000).toISOString().slice(0, 10);

export default function Orders({ start = false, open, preset }: { start?: boolean; open?: string; preset?: [string, number][] }) {
  useLang();
  const [view, setView] = useState<"list" | "new" | "review" | "done" | "detail">(start || preset ? "new" : "list");
  const [detail, setDetail] = useState<Detail>();
  const [orders, setOrders] = useState<Order[]>();
  const [search, setSearch] = useState("");
  const [items, setItems] = useState<Item[]>([]);
  const [currency, setCurrency] = useState("");
  const [suppliedBy, setSuppliedBy] = useState("");   // M60.G10: the dealer whose price list and stock this retailer sees
  const [cart, setCart] = useState<Record<string, number>>({});
  const [names, setNames] = useState<Record<string, string>>({});
  const [pay, setPay] = useState<{ allowed: string[]; default: string }>();
  const [method, setMethod] = useState("");
  const [date, setDate] = useState(tomorrow());
  const [quote, setQuote] = useState<Quote>();
  const [placed, setPlaced] = useState<{ order_no: string; status: string; total: number | null; currency?: string }>();
  const [ref, setRef] = useState(() => crypto.randomUUID());   // one order per cart, however often Submit is sent
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [info, setInfo] = useState("");

  const lines = useMemo(() => Object.entries(cart).filter(([, q]) => q > 0).map(([product_id, quantity]) => ({ product_id, quantity })), [cart]);
  const body = () => ({ client_ref: ref, requested_delivery_date: date, payment_method: method || undefined, lines });
  const run = async (work: () => Promise<void>) => {
    setBusy(true); setErr("");
    try { await work(); } catch (x) { setErr(x instanceof Error ? x.message : t("orders.failed")); }
    setBusy(false);
  };

  useEffect(() => { if (view === "list") run(async () => setOrders(await call<Order[]>("orders"))); }, [view]);
  useEffect(() => { if (open) run(async () => { setDetail(await call<Detail>(`orders/${open}`)); setView("detail"); }); }, [open]);
  const waiting = view === "detail" && detail?.payments?.some((p) => p.status === "PENDING") ? detail.id : undefined;
  useEffect(() => {   // an M-Pesa prompt is out: watch for the answer
    if (!waiting) return;
    const id = setInterval(() => { call<Detail>(`orders/${waiting}`).then(setDetail).catch(() => {}); }, 5_000);
    return () => clearInterval(id);
  }, [waiting]);
  const onWay = view === "detail" && detail?.tracking.stage === "on_the_way" ? detail.id : undefined;
  useEffect(() => {   // on the way: follow the vehicle and the arrival time
    if (!onWay) return;
    const id = setInterval(() => { call<Detail>(`orders/${onWay}`).then(setDetail).catch(() => {}); }, 30_000);
    return () => clearInterval(id);
  }, [onWay]);
  useEffect(() => {   // the assistant's draft: each SKU looked up in this account's catalogue; unknown ones are left out
    if (!preset) return;
    run(async () => {
      for (const [sku, n] of preset) {
        const hit = (await call<{ items: Item[] }>(`catalog?search=${encodeURIComponent(sku)}`)).items.find((i) => i.sku.toUpperCase() === sku.toUpperCase());
        if (hit) { setCart((c) => ({ ...c, [hit.product_id]: n })); setNames((m) => ({ ...m, [hit.product_id]: hit.name })); }
      }
    });
  }, [preset]);
  useEffect(() => {
    if (view !== "new") return;
    const id = setTimeout(() => run(async () => {
      const c = await call<{ currency: string; items: Item[]; supplied_by?: string }>(`catalog?search=${encodeURIComponent(search)}`);
      setItems(c.items); setCurrency(c.currency); setSuppliedBy(c.supplied_by ?? "");
      setNames((n) => ({ ...n, ...Object.fromEntries(c.items.map((i) => [i.product_id, i.name])) }));
    }), 300);
    return () => clearTimeout(id);
  }, [view, search]);
  useEffect(() => { if (view === "new" && !pay) call<{ allowed: string[]; default: string }>("payment-options").then((p) => { setPay(p); setMethod(p.default); }, () => {}); }, [view]);

  const qty = (id: string, q: number) => setCart((c) => ({ ...c, [id]: Math.max(0, q) }));
  const startNew = () => { setCart({}); setRef(crypto.randomUUID()); setQuote(undefined); setPlaced(undefined); setDate(tomorrow()); setView("new"); };

  return (
    <section className="panel orders">
      {err && <p role="alert" className="error">{err}</p>}
      {view === "list" && (<>
        <Button size="md" kind="primary" onClick={startNew}>{t("orders.new")}</Button>
        {orders === undefined ? <p className="muted">{t("chats.loading")}</p> : orders.length === 0 ? <p className="muted">{t("orders.none")}</p> : (
          <ul className="order-list">{orders.map((o) => (
            <li key={o.id}><button className="card order-row" onClick={() => run(async () => { setDetail(await call<Detail>(`orders/${o.id}`)); setView("detail"); })}>
              <strong>{o.order_no}</strong>
              <span>{t("orders.status")}: {tCode("orders.st.", status(o.status))} · {t("orders.delivery")}: {o.requested_delivery_date}</span>
              <span className="muted">{money(o.currency, o.total)}</span></button></li>))}</ul>)}
      </>)}
      {view === "new" && (<>
        {suppliedBy && <span className="muted">{t("dealer.suppliedBy")}: {suppliedBy}</span>}
        <input type="search" aria-label={t("orders.search")} placeholder={t("orders.search")} value={search} onChange={(e) => setSearch(e.target.value)} />
        <ul className="order-list">{items.map((i) => (
          <li key={i.product_id} className="card">
            <strong>{i.name}</strong><span className="muted">{i.sku} · {i.uom} {i.unit_price !== null && `· ${money(currency, i.unit_price)}`}</span>
            <label>{t("orders.qty")}<input type="number" min={0} step={1} inputMode="numeric" value={cart[i.product_id] ?? 0}
              onChange={(e) => qty(i.product_id, Number(e.target.value))} /></label>
          </li>))}
          {!busy && items.length === 0 && <li className="muted">{t("orders.noProducts")}</li>}</ul>
        <div className="card">
          <h2>{t("orders.cart")} ({lines.length})</h2>
          {lines.map((l) => <span key={l.product_id}>{names[l.product_id]} × {l.quantity} <button className="link" onClick={() => qty(l.product_id, 0)}>{t("orders.remove")}</button></span>)}
          <label>{t("orders.delivery")}<input type="date" min={tomorrow()} value={date} onChange={(e) => setDate(e.target.value)} required /></label>
          {pay && <label>{t("orders.payment")}<select value={method} onChange={(e) => setMethod(e.target.value)}>
            {pay.allowed.map((m) => <option key={m} value={m}>{t(`orders.pay.${m}` as "orders.pay.cash")}</option>)}</select></label>}
          <Button size="md" kind="primary" disabled={busy || lines.length === 0 || !date}
            onClick={() => run(async () => { setQuote(await call<Quote>("orders/quote", body())); setView("review"); })}>{t("orders.review")}</Button>
          <Button size="md" kind="secondary" onClick={() => setView("list")}>{t("login.back")}</Button>
        </div>
      </>)}
      {view === "review" && quote && (
        <div className="card">
          <h2>{t("orders.reviewTitle")}</h2>
          {quote.lines.map((l) => <span key={l.product_id}>{l.name} ({l.sku}) × {l.quantity} {l.uom} {l.line_total !== null && `= ${money(quote.currency, l.line_total)}`}</span>)}
          <strong>{t("orders.total")}: {quote.total === null ? t("orders.priceHidden") : money(quote.currency, quote.total)}</strong>
          <span className="muted">{t("orders.delivery")}: {date} · {t("orders.payment")}: {t(`orders.pay.${quote.payment_method}` as "orders.pay.cash")}</span>
          <span className="muted">{t("orders.promoNote")}</span>
          <Button size="md" kind="primary" disabled={busy}
            onClick={() => run(async () => { setPlaced(await call("orders", body())); setView("done"); })}>{busy ? t("orders.sending") : t("orders.submit")}</Button>
          <Button size="md" kind="secondary" disabled={busy} onClick={() => setView("new")}>{t("orders.change")}</Button>
        </div>)}
      {view === "detail" && detail && (
        <div className="card">
          <h2>{detail.order_no}</h2>
          <ol className="stages" aria-label={t("orders.tracking")}>{detail.tracking.stages.map((st) => (
            <li key={st} aria-current={st === detail.tracking.stage ? "step" : undefined}
              className={detail.tracking.stages.indexOf(st) <= detail.tracking.stages.indexOf(detail.tracking.stage) ? "done" : ""}>{t(`orders.stage.${st}` as "orders.stage.received")}</li>))}
            {detail.tracking.stage === "cancelled" && <li aria-current="step" className="done">{t("orders.stage.cancelled")}</li>}</ol>
          {detail.tracking.delivered_at ? <span>{t("orders.deliveredAt")}: {detail.tracking.delivered_at.slice(0, 16).replace("T", " ")}</span>
            : detail.tracking.eta_date && detail.tracking.stage !== "cancelled" && <span>{t("orders.eta")}: {detail.tracking.eta_date}</span>}
          {/* trip progress from the ERP (stops done, estimated arrival from the vehicle's live position when the driver's phone reports it) */}
          {detail.tracking.stage === "on_the_way" && detail.tracking.eta
            && <span>{t("orders.arrives")}: {new Date(detail.tracking.eta).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span>}
          {detail.tracking.stage === "on_the_way" && detail.tracking.stops_before !== null
            && <span>{t("orders.stopsBefore").replace("{n}", String(detail.tracking.stops_before))}</span>}
          {detail.tracking.stage === "on_the_way" && detail.tracking.vehicle_position
            && <VehicleMap lat={detail.tracking.vehicle_position.lat} lng={detail.tracking.vehicle_position.lng} label={t("orders.vehicleHere")} />}
          {detail.lines.map((l) => <span key={l.product_id}>{l.product_name} ({l.sku}) × {l.ordered_quantity} {l.unit}</span>)}
          <strong>{t("orders.total")}: {detail.total === null ? t("orders.priceHidden") : money(detail.currency, detail.total)}</strong>
          {detail.pay_code && detail.payment_status && (<>
            <span>{t("dealer.mpesa")}: {t(`dealer.pay.${detail.payment_status}` as "dealer.pay.PAID")}{detail.supplied_by && ` · ${t("orders.payTo")}: ${detail.supplied_by}`}</span>
            <span className="muted">{t("dealer.payCode")}: <strong>{detail.pay_code}</strong> · {t("dealer.paidSoFar")}: {money(detail.currency, detail.paid_amount ?? 0)}{detail.amount_due !== null && ` · ${t("dealer.due")}: ${money(detail.currency, detail.amount_due ?? 0)}`}</span>
            {(detail.payments ?? []).map((p) => <span key={p.id} className="muted">{p.receipt ?? "…"} · {money(detail.currency, p.amount ?? p.amount_requested)} · {t(`dealer.payStatus.${p.status}` as "dealer.payStatus.PENDING")}</span>)}
            {info && <p role="status">{info}</p>}
            {["ACCEPTED", "DELIVERED"].includes(status(detail.status)) && (detail.amount_due ?? 0) > 0 && !waiting && <Button size="md" kind="primary" disabled={busy}
              onClick={() => run(async () => { await call(`orders/${detail.id}/pay-mpesa`, {}); setInfo(t("orders.payPrompt")); setDetail(await call<Detail>(`orders/${detail.id}`)); })}>{t("orders.payMpesa")}</Button>}
          </>)}
          {detail.invoices.map((i) => (
            <span key={i.id}>{t("orders.invoice")} {i.invoice_no} · {tCode("invoice.st.", status(i.status))} {money(detail.currency, i.total_amount)}
              {!["PAID", "CANCELLED", "DRAFT"].includes(status(i.status)) && <button className="link" disabled={busy}
                onClick={async () => {
                  const w = window.open("", "_blank"); if (w) w.opener = null;   // opened on the tap: phones block later pop-ups
                  setBusy(true); setErr("");
                  try { const { url } = await call<{ url: string }>(`invoices/${i.id}/pay-link`, {}); if (w) w.location.href = url; else window.location.href = url; }
                  catch (x) { w?.close(); setErr(x instanceof Error ? x.message : t("orders.failed")); }
                  setBusy(false); }}>{t("orders.pay")}</button>}</span>))}
          {/* M54.S02.T001: the partner may withdraw the order until staff confirm it; after that the sales team decides */}
          {["DRAFT", "PENDING"].includes(status(detail.status)) && <Button size="md" kind="secondary" disabled={busy}
            onClick={() => window.confirm(t("orders.cancelAsk")) && run(async () => {
              await call(`orders/${detail.id}/cancel`, {}); setDetail(await call<Detail>(`orders/${detail.id}`)); })}>{t("orders.cancel")}</Button>}
          <Button size="md" kind="primary" onClick={() => {
            setCart(Object.fromEntries(detail.lines.map((l) => [l.product_id, l.ordered_quantity])));
            setNames((n) => ({ ...n, ...Object.fromEntries(detail.lines.map((l) => [l.product_id, l.product_name])) }));
            setRef(crypto.randomUUID()); setQuote(undefined); setPlaced(undefined); setDate(tomorrow()); setView("new");
          }}>{t("orders.again")}</Button>
          <span className="muted">{t("orders.againNote")}</span>
          <Button size="md" kind="secondary" onClick={() => { setInfo(""); setView("list"); }}>{t("orders.mine")}</Button>
        </div>)}
      {view === "done" && placed && (
        <div className="card" role="status">
          <h2>{t("orders.placed")} {placed.order_no}</h2>
          <span>{t("orders.status")}: {tCode("orders.st.", status(placed.status))}</span>
          {placed.total !== null && placed.currency && <span>{t("orders.total")}: {money(placed.currency, placed.total)}</span>}
          <span className="muted">{t("orders.next")}</span>
          <Button size="md" kind="primary" onClick={() => setView("list")}>{t("orders.mine")}</Button>
        </div>)}
    </section>
  );
}
