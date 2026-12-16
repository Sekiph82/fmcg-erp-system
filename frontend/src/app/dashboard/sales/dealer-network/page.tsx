"use client";

// M60.G10 dealer network (sales manager): dealer tier and customer record, which dealer serves which retailer (assign / reassign),
// RRP and price floor, dealer stock and sell-out. The dealer's own screens are in POVU CONNECT.
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { dealerApi, type Dealer, type MpesaAccountIn, type RetailerRow } from "@/lib/dealer-network";
import { Table } from "@/components/ui/Table";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { tx } from "@/lib/i18n/core";

type Tab = "dealers" | "retailers" | "guides" | "stock" | "sellout" | "mpesa";
const errText = (e: unknown) => (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? tx("Something went wrong.");

export default function DealerNetworkPage() {
  const [tab, setTab] = useState<Tab>("dealers");
  const tabs: [Tab, string][] = [["dealers", tx("Dealers")], ["retailers", tx("Retailers")], ["guides", tx("RRP and price floor")], ["stock", tx("Dealer stock")], ["sellout", tx("Sell-out")], ["mpesa", tx("M-Pesa")]];
  return (
    <div>
      <h1 className="text-2xl font-bold text-gray-900">{tx("Dealer network")}</h1>
      <p className="mt-1 mb-4 text-sm text-gray-500">{tx("Dealers buy at their tier price and serve the retailers assigned to them; the ERP sees the whole chain.")}</p>
      <div role="tablist" className="mb-4 flex gap-2">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`rounded-lg px-3 py-1.5 text-sm ${tab === k ? "bg-indigo-600 text-white" : "bg-gray-100 text-gray-700"}`}>{label}</button>))}
      </div>
      {tab === "dealers" && <Dealers />}
      {tab === "retailers" && <Retailers />}
      {tab === "guides" && <Guides />}
      {tab === "stock" && <StockTab />}
      {tab === "sellout" && <SellOutTab />}
      {tab === "mpesa" && <MpesaTab />}
    </div>
  );
}

function Dealers() {
  const qc = useQueryClient();
  const dealers = useQuery({ queryKey: ["dn-dealers"], queryFn: dealerApi.dealers });
  const tiers = useQuery({ queryKey: ["dn-tiers"], queryFn: dealerApi.tiers });
  const [tierForm, setTierForm] = useState({ code: "", name: "", price_list_id: "" });
  const [err, setErr] = useState("");
  const addTier = useMutation({
    mutationFn: () => dealerApi.createTier({ code: tierForm.code, name: tierForm.name, price_list_id: tierForm.price_list_id || null }),
    onSuccess: () => { setErr(""); setTierForm({ code: "", name: "", price_list_id: "" }); qc.invalidateQueries({ queryKey: ["dn-tiers"] }); },
    onError: (e) => setErr(errText(e)),
  });
  const setTier = useMutation({
    mutationFn: (v: { d: Dealer; tier_id: string | null }) => dealerApi.setDealer(v.d.id, { tier_id: v.tier_id, customer_id: v.d.customer_id }),
    onSuccess: () => { setErr(""); qc.invalidateQueries({ queryKey: ["dn-dealers"] }); },
    onError: (e) => setErr(errText(e)),
  });
  return (
    <div className="space-y-4">
      {err && <p role="alert" className="text-sm text-red-600">{err}</p>}
      <div className="flex flex-wrap items-end gap-2">
        <Input label={tx("Tier code")} value={tierForm.code} onChange={(e) => setTierForm({ ...tierForm, code: e.target.value })} />
        <Input label={tx("Tier name")} value={tierForm.name} onChange={(e) => setTierForm({ ...tierForm, name: e.target.value })} />
        <Input label={tx("Price list id")} value={tierForm.price_list_id} onChange={(e) => setTierForm({ ...tierForm, price_list_id: e.target.value })} />
        <Button disabled={!tierForm.code || !tierForm.name} onClick={() => addTier.mutate()}>{tx("Add tier")}</Button>
      </div>
      <Table keyField="id" data={dealers.data ?? []} columns={[
        { header: tx("Code"), accessor: "code", className: "font-mono text-xs" },
        { header: tx("Name"), accessor: "name" },
        { header: tx("Region"), accessor: (r) => r.region ?? "—" },
        { header: tx("Retailers"), accessor: "retailers" },
        { header: tx("Open orders"), accessor: "open_orders" },
        { header: tx("Customer record"), accessor: (r) => (r.customer_id ? tx("Linked") : tx("Not linked")) },
        { header: tx("Tier"), accessor: (r) => (
          <select aria-label={tx("Tier")} value={r.tier_id ?? ""} onChange={(e) => setTier.mutate({ d: r, tier_id: e.target.value || null })}
            className="rounded border border-gray-300 px-2 py-1 text-sm">
            <option value="">{tx("No tier")}</option>
            {(tiers.data ?? []).filter((t) => t.is_active).map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>) },
      ]} />
    </div>
  );
}

function Retailers() {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [unassigned, setUnassigned] = useState(false);
  const [choice, setChoice] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const dealers = useQuery({ queryKey: ["dn-dealers"], queryFn: dealerApi.dealers });
  const rows = useQuery({ queryKey: ["dn-retailers", search, unassigned], queryFn: () => dealerApi.retailers({ search: search || undefined, unassigned }) });
  const names = Object.fromEntries((dealers.data ?? []).map((d) => [d.id, d.name]));
  const assign = useMutation({
    mutationFn: (r: RetailerRow) => dealerApi.assign({ customer_id: r.customer_id, distributor_id: choice[r.customer_id] }),
    onSuccess: (out: { territory_mismatch: boolean }) => { setMsg(out.territory_mismatch ? tx("Assigned. The retailer's region differs from the dealer's region.") : tx("Assigned.")); qc.invalidateQueries({ queryKey: ["dn-retailers"] }); qc.invalidateQueries({ queryKey: ["dn-dealers"] }); },
    onError: (e) => setMsg(errText(e)),
  });
  const unassign = useMutation({
    mutationFn: (r: RetailerRow) => dealerApi.unassign(r.customer_id),
    onSuccess: () => { setMsg(tx("The retailer now orders from the company.")); qc.invalidateQueries({ queryKey: ["dn-retailers"] }); qc.invalidateQueries({ queryKey: ["dn-dealers"] }); },
    onError: (e) => setMsg(errText(e)),
  });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <Input label={tx("Search")} value={search} onChange={(e) => setSearch(e.target.value)} />
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={unassigned} onChange={(e) => setUnassigned(e.target.checked)} />{tx("Without a dealer")}</label>
      </div>
      {msg && <p role="status" className="text-sm text-gray-700">{msg}</p>}
      <Table keyField="customer_id" data={rows.data ?? []} columns={[
        { header: tx("Retailer"), accessor: "name" },
        { header: tx("Region"), accessor: (r) => r.region ?? "—" },
        { header: tx("Dealer"), accessor: (r) => (r.distributor_id ? names[r.distributor_id] ?? "—" : tx("Company (no dealer)")) },
        { header: tx("Assign to"), accessor: (r) => (
          <div className="flex gap-2">
            <select aria-label={tx("Dealer")} value={choice[r.customer_id] ?? ""} onChange={(e) => setChoice({ ...choice, [r.customer_id]: e.target.value })}
              className="rounded border border-gray-300 px-2 py-1 text-sm">
              <option value="">{tx("Choose a dealer")}</option>
              {(dealers.data ?? []).filter((d) => d.status === "ACTIVE").map((d) => <option key={d.id} value={d.id}>{d.name}{d.region ? ` (${d.region})` : ""}</option>)}
            </select>
            <Button disabled={!choice[r.customer_id] || choice[r.customer_id] === r.distributor_id} onClick={() => assign.mutate(r)}>{r.distributor_id ? tx("Reassign") : tx("Assign")}</Button>
            {r.distributor_id && <Button variant="secondary" onClick={() => window.confirm(tx("The retailer will order from the company again. Continue?")) && unassign.mutate(r)}>{tx("Remove dealer")}</Button>}
          </div>) },
      ]} />
    </div>
  );
}

function Guides() {
  const qc = useQueryClient();
  const guides = useQuery({ queryKey: ["dn-guides"], queryFn: dealerApi.guides });
  const [f, setF] = useState({ product_id: "", rrp: "", price_floor: "" });
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => dealerApi.putGuide(f.product_id, { rrp: f.rrp === "" ? null : Number(f.rrp), price_floor: f.price_floor === "" ? null : Number(f.price_floor) }),
    onSuccess: () => { setErr(""); qc.invalidateQueries({ queryKey: ["dn-guides"] }); },
    onError: (e) => setErr(errText(e)),
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-gray-500">{tx("A dealer cannot price below the floor. Above the recommended price is allowed and flagged to the dealer.")}</p>
      {err && <p role="alert" className="text-sm text-red-600">{err}</p>}
      <div className="flex flex-wrap items-end gap-2">
        <Input label={tx("Product id")} value={f.product_id} onChange={(e) => setF({ ...f, product_id: e.target.value })} />
        <Input label={tx("RRP")} type="number" min={0} value={f.rrp} onChange={(e) => setF({ ...f, rrp: e.target.value })} />
        <Input label={tx("Price floor")} type="number" min={0} value={f.price_floor} onChange={(e) => setF({ ...f, price_floor: e.target.value })} />
        <Button disabled={!f.product_id} onClick={() => save.mutate()}>{tx("Save")}</Button>
      </div>
      <Table keyField="product_id" data={guides.data ?? []} columns={[
        { header: tx("SKU"), accessor: "sku", className: "font-mono text-xs" }, { header: tx("Product"), accessor: "name" },
        { header: tx("RRP"), accessor: (r) => r.rrp ?? "—" }, { header: tx("Price floor"), accessor: (r) => r.price_floor ?? "—" },
      ]} />
    </div>
  );
}

function StockTab() {
  const [dealer, setDealer] = useState("");
  const dealers = useQuery({ queryKey: ["dn-dealers"], queryFn: dealerApi.dealers });
  const rows = useQuery({ queryKey: ["dn-stock", dealer], queryFn: () => dealerApi.stock(dealer || undefined) });
  return (
    <div className="space-y-4">
      <select aria-label={tx("Dealer")} value={dealer} onChange={(e) => setDealer(e.target.value)} className="rounded border border-gray-300 px-2 py-1 text-sm">
        <option value="">{tx("All dealers")}</option>
        {(dealers.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
      </select>
      <Table keyField={(r) => `${r.distributor_id}-${r.sku}`} data={rows.data ?? []} columns={[
        { header: tx("Dealer"), accessor: "distributor_name" }, { header: tx("SKU"), accessor: "sku", className: "font-mono text-xs" }, { header: tx("Product"), accessor: "name" },
        { header: tx("Received from company"), accessor: (r) => r.received_from_company ?? 0 }, { header: tx("Sold to retailers"), accessor: (r) => r.sold_to_retailers ?? 0 },
        { header: tx("On hand"), accessor: "on_hand" }, { header: tx("Reserved"), accessor: "reserved" }, { header: tx("Available"), accessor: "available" },
      ]} />
    </div>
  );
}

function SellOutTab() {
  const [group, setGroup] = useState("dealer");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const rows = useQuery({ queryKey: ["dn-sellout", group, from, to], queryFn: () => dealerApi.sellOut(group, from, to) });
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-3">
        <select aria-label={tx("Group by")} value={group} onChange={(e) => setGroup(e.target.value)} className="rounded border border-gray-300 px-2 py-1 text-sm">
          <option value="dealer">{tx("Dealer")}</option><option value="retailer">{tx("Retailer")}</option><option value="sku">{tx("SKU")}</option>
        </select>
        <Input label={tx("From")} type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        <Input label={tx("To")} type="date" value={to} onChange={(e) => setTo(e.target.value)} />
      </div>
      <Table keyField={(r) => `${r.name}-${r.sku ?? ""}`} data={rows.data ?? []} columns={[
        { header: tx("Name"), accessor: "name" }, { header: tx("Orders"), accessor: "orders" }, { header: tx("Quantity"), accessor: "quantity" },
        { header: tx("Value"), accessor: (r) => r.value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) },
      ]} />
    </div>
  );
}

const EMPTY_ACCOUNT: MpesaAccountIn = { kind: "paybill", shortcode: "", till_number: "", account_rule: "order_code", environment: "sandbox", consumer_key: "", consumer_secret: "", passkey: "", is_active: true };

// A dealer's own M-Pesa number (Paybill or Buy Goods till) with its Daraja keys, and the receipts nobody could be matched to.
function MpesaTab() {
  const qc = useQueryClient();
  const [dealer, setDealer] = useState("");
  const [form, setForm] = useState<MpesaAccountIn>(EMPTY_ACCOUNT);
  const [err, setErr] = useState("");
  const [note, setNote] = useState<Record<string, string>>({});
  const [target, setTarget] = useState<Record<string, string>>({});
  const dealers = useQuery({ queryKey: ["dn-dealers"], queryFn: dealerApi.dealers });
  const acct = useQuery({ queryKey: ["dn-mpesa", dealer], queryFn: () => dealerApi.mpesaAccount(dealer), enabled: !!dealer });
  const review = useQuery({ queryKey: ["dn-mpesa-review"], queryFn: dealerApi.mpesaReview });
  const payments = useQuery({ queryKey: ["dn-mpesa-pay", dealer], queryFn: () => dealerApi.mpesaPayments(dealer || undefined) });
  const a = acct.data;
  const pick = (id: string) => {
    setDealer(id);
    setForm(EMPTY_ACCOUNT);
    dealerApi.mpesaAccount(id).then((x) => x.configured && setForm({ ...EMPTY_ACCOUNT, kind: x.kind ?? "paybill", shortcode: x.shortcode ?? "", till_number: x.till_number ?? "",
      account_rule: x.account_rule ?? "order_code", environment: x.environment ?? "sandbox", is_active: x.is_active ?? true })).catch(() => undefined);
  };
  const save = useMutation({
    mutationFn: () => dealerApi.putMpesaAccount(dealer, { ...form, till_number: form.till_number || null }),
    onSuccess: () => { setErr(""); setForm((f) => ({ ...f, consumer_key: "", consumer_secret: "", passkey: "" })); qc.invalidateQueries({ queryKey: ["dn-mpesa", dealer] }); },
    onError: (e) => setErr(errText(e)),
  });
  const done = () => { setErr(""); qc.invalidateQueries({ queryKey: ["dn-mpesa-review"] }); qc.invalidateQueries({ queryKey: ["dn-mpesa-pay"] }); };
  const give = useMutation({ mutationFn: (id: string) => dealerApi.assignPaymentDealer(id, target[id]), onSuccess: done, onError: (e) => setErr(errText(e)) });
  const close = useMutation({ mutationFn: (id: string) => dealerApi.resolvePayment(id, note[id] ?? ""), onSuccess: done, onError: (e) => setErr(errText(e)) });
  const set = (k: keyof MpesaAccountIn) => (e: { target: { value: string } }) => setForm({ ...form, [k]: e.target.value });
  const cls = "rounded border border-gray-300 px-2 py-1 text-sm";
  return (
    <div className="space-y-6">
      {err && <p role="alert" className="text-sm text-red-600">{err}</p>}
      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-gray-900">{tx("Dealer M-Pesa number")}</h2>
        <p className="text-sm text-gray-500">{tx("Retailers pay a dealer into the dealer's own Paybill or till. The keys are kept encrypted and are never shown again.")}</p>
        <select aria-label={tx("Dealer")} value={dealer} onChange={(e) => pick(e.target.value)} className={cls}>
          <option value="">{tx("Choose a dealer")}</option>
          {(dealers.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
        </select>
        {dealer && (
          <div className="space-y-3">
            <p role="status" className="text-sm text-gray-700">{a?.ready ? tx("M-Pesa is ready for this dealer.") : tx("M-Pesa is not ready for this dealer yet.")}
              {a?.credentials && ` ${tx("Keys saved")}: ${Object.entries(a.credentials).filter(([, v]) => v).length}/3`}</p>
            <div className="flex flex-wrap items-end gap-2">
              <label className="text-sm text-gray-700">{tx("Type")}
                <select value={form.kind} onChange={set("kind")} className={`${cls} ml-1`}><option value="paybill">{tx("Paybill")}</option><option value="till">{tx("Buy Goods till")}</option></select></label>
              <Input label={tx("Paybill or store number")} value={form.shortcode} onChange={set("shortcode")} />
              {form.kind === "till" && <Input label={tx("Till number")} value={form.till_number ?? ""} onChange={set("till_number")} />}
              <label className="text-sm text-gray-700">{tx("Payer types")}
                <select value={form.account_rule} onChange={set("account_rule")} className={`${cls} ml-1`}><option value="order_code">{tx("Order pay code")}</option><option value="retailer_code">{tx("Retailer code")}</option></select></label>
              <label className="text-sm text-gray-700">{tx("Environment")}
                <select value={form.environment} onChange={set("environment")} className={`${cls} ml-1`}><option value="sandbox">{tx("Sandbox")}</option><option value="production">{tx("Production")}</option></select></label>
            </div>
            <div className="flex flex-wrap items-end gap-2">
              <Input label={tx("Consumer key")} type="password" autoComplete="off" value={form.consumer_key ?? ""} onChange={set("consumer_key")} />
              <Input label={tx("Consumer secret")} type="password" autoComplete="off" value={form.consumer_secret ?? ""} onChange={set("consumer_secret")} />
              <Input label={tx("Passkey")} type="password" autoComplete="off" value={form.passkey ?? ""} onChange={set("passkey")} />
              <Button disabled={!form.shortcode || save.isPending} onClick={() => save.mutate()}>{tx("Save M-Pesa number")}</Button>
            </div>
            {a?.urls && (
              <div className="rounded border border-gray-200 bg-gray-50 p-3 text-xs text-gray-700">
                <p className="mb-1 font-medium">{tx("Addresses for the dealer's Daraja app")}</p>
                <p className="font-mono break-all">{a.urls.stk_callback}</p>
                <p className="font-mono break-all">{a.urls.c2b_validation}</p>
                <p className="font-mono break-all">{a.urls.c2b_confirmation}</p>
              </div>)}
            {a && <p className="text-sm text-gray-600">{tx("The dealer pays the company Paybill {paybill} with the account {account}.", { paybill: a.company_paybill.shortcode ?? "-", account: a.company_paybill.account ?? "-" })}</p>}
          </div>)}
      </section>
      <section className="space-y-2">
        <h2 className="text-lg font-semibold text-gray-900">{tx("Payments waiting for review")}</h2>
        <Table keyField={(r) => r.id} data={review.data ?? []} columns={[
          { header: tx("Receipt"), accessor: (r) => r.receipt ?? "", className: "font-mono text-xs" }, { header: tx("Dealer"), accessor: (r) => r.dealer ?? "-" },
          { header: tx("Amount"), accessor: (r) => r.amount ?? 0 }, { header: tx("Account typed"), accessor: (r) => r.bill_ref ?? "" }, { header: tx("Why"), accessor: (r) => r.review_note ?? "" },
          { header: tx("Action"), accessor: (r) => (
            <div className="flex flex-wrap items-center gap-1">
              {r.direction === "upstream" && r.applied === 0 && (<>
                <select aria-label={tx("Dealer")} value={target[r.id] ?? ""} onChange={(e) => setTarget({ ...target, [r.id]: e.target.value })} className={cls}>
                  <option value="">{tx("Choose a dealer")}</option>{(dealers.data ?? []).map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}</select>
                <Button disabled={!target[r.id]} onClick={() => give.mutate(r.id)}>{tx("Book for dealer")}</Button></>)}
              <input aria-label={tx("Note")} placeholder={tx("Note")} value={note[r.id] ?? ""} onChange={(e) => setNote({ ...note, [r.id]: e.target.value })} className={cls} />
              <Button variant="secondary" disabled={(note[r.id] ?? "").trim().length < 3} onClick={() => close.mutate(r.id)}>{tx("Close")}</Button>
            </div>) },
        ]} />
      </section>
      <section className="space-y-2">
        <h2 className="text-lg font-semibold text-gray-900">{tx("M-Pesa receipts")}</h2>
        <Table keyField={(r) => r.id} data={payments.data ?? []} columns={[
          { header: tx("Receipt"), accessor: (r) => r.receipt ?? "", className: "font-mono text-xs" }, { header: tx("Status"), accessor: "status" }, { header: tx("Match"), accessor: "match_status" },
          { header: tx("Amount"), accessor: (r) => r.amount ?? 0 }, { header: tx("Applied"), accessor: "applied" }, { header: tx("Paid"), accessor: (r) => r.paid_at?.slice(0, 16).replace("T", " ") ?? "" },
        ]} />
      </section>
    </div>
  );
}
