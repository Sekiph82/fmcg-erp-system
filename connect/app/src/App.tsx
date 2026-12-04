import { useEffect, useState } from "react";
import { TooltipProvider } from "@vector-im/compound-web";
import ChatIcon from "@vector-im/compound-design-tokens/assets/web/icons/chat";
import CallIcon from "@vector-im/compound-design-tokens/assets/web/icons/voice-call";
import OrdersIcon from "@vector-im/compound-design-tokens/assets/web/icons/document";
import AlertsIcon from "@vector-im/compound-design-tokens/assets/web/icons/notifications";
import ProfileIcon from "@vector-im/compound-design-tokens/assets/web/icons/user-profile";
import { BASE_URL, getClient, resume, sdk } from "./matrix";
import { type Key, t, useLang } from "./i18n";
import Login from "./Login";
import ChatList from "./ChatList";
import Conversation from "./Conversation";
import Profile from "./Profile";
import NewChat from "./NewChat";
import Orders from "./Orders";
import { unread, useClientTick } from "./rooms";

// ERP pages open in POVU ERP itself; the ERP decides what this account may see.
const ERP = (import.meta.env.VITE_ERP_URL as string | undefined) ?? "http://localhost:3000";
type Tab = "chats" | "calls" | "orders" | "alerts" | "profile";
const TABS: { id: Tab; icon: typeof ChatIcon; label: Key }[] = [
  { id: "chats", icon: ChatIcon, label: "tab.chats" }, { id: "calls", icon: CallIcon, label: "tab.calls" },
  { id: "orders", icon: OrdersIcon, label: "tab.orders" }, { id: "alerts", icon: AlertsIcon, label: "tab.alerts" },
  { id: "profile", icon: ProfileIcon, label: "tab.profile" },
];

// Customers/distributors sign in by phone as @p-<portal user id>: their orders live in the POVU partner portal, not the staff ERP,
// and staff-only screens (ERP alerts) are not offered to them. The ERP still enforces access on every page.
const isPartner = (userId: string | null) => /^@p-[0-9a-f]{32}:/.test(userId ?? "");
// Supplier contacts sign in by phone as @s-<supplier portal user id> (M54.S02.T001): chats only; POs stay in the supplier portal.
const isSupplier = (userId: string | null) => /^@s-[0-9a-f]{32}:/.test(userId ?? "");

function ErpPanel({ text, path, open = "erp.open" }: { text: Key; path: string; open?: Key }) {
  return <section className="panel"><p>{t(text)}</p><a className="erp-link" href={ERP + path} target="_blank" rel="noopener">{t(open)}</a></section>;
}

function Home({ onSignedOut }: { onSignedOut: () => void }) {
  useLang(); useClientTick();
  const [openOrder] = useState(() => {   // a tapped order notice opens that order (/?order=); the ERP checks it is this account's
    const o = new URLSearchParams(window.location.search).get("order");
    if (o) window.history.replaceState(null, "", "/");
    return o && /^[0-9a-f-]{36}$/.test(o) ? o : undefined;
  });
  const [preset] = useState(() => {   // an assistant order draft (/?cart=SKU:qty,...) opens Orders on that cart; nothing is ordered
    const raw = new URLSearchParams(window.location.search).get("cart");
    if (raw) window.history.replaceState(null, "", "/");
    const out = (raw ?? "").split(",").map((x) => x.split(":")).filter(([s, n]) => /^POVU-[A-Z0-9-]{1,60}$/i.test(s ?? "") && /^\d{1,4}$/.test(n ?? ""))
      .slice(0, 20).map(([s, n]) => [s, Number(n)] as [string, number]);
    return out.length ? out : undefined;
  });
  const [tab, setTab] = useState<Tab>(openOrder || preset ? "orders" : "chats");
  const [roomId, setRoomId] = useState<string | undefined>(() => {   // a tapped push notification opens its room (/?room=)
    const r = new URLSearchParams(window.location.search).get("room") ?? undefined;
    if (r) window.history.replaceState(null, "", "/");
    return r;
  });
  const [newChat, setNewChat] = useState(false);
  const [orderStart, setOrderStart] = useState(0);   // > 0: Orders opens on a new cart (chat action "New order")
  const c = getClient();
  const me = c?.getUserId() ?? null;
  useEffect(() => {   // partners get their POVU Assistant chat (made by the ERP on first use, kept afterwards)
    if (!isPartner(me)) return;
    fetch(`${BASE_URL}/erp-api/api/v1/portal-self/assistant`, { method: "POST", headers: { Authorization: `Bearer ${c!.getAccessToken()}` } })
      .catch(() => {});   // offline or CONNECT not live: the next start tries again
  }, [me]);
  if (!c) return null;   // signed out: App switches to the login screen
  const offline = [sdk.SyncState.Error, sdk.SyncState.Reconnecting].includes(c.getSyncState()!);
  const partner = isPartner(c.getUserId());
  const tabs = partner ? TABS.filter((x) => x.id !== "alerts") : isSupplier(c.getUserId()) ? TABS.filter((x) => x.id !== "alerts" && x.id !== "orders") : TABS;
  const total = c.getRooms().reduce((n, r) => n + (r.getMyMembership() === "join" ? unread(r) : 0), 0);

  if (newChat) return <NewChat onOpen={(id) => { setNewChat(false); setRoomId(id); }} onClose={() => setNewChat(false)} />;
  if (roomId) return <><Offline show={offline} /><Conversation roomId={roomId} onBack={() => setRoomId(undefined)}
    onOrder={partner ? () => { setRoomId(undefined); setTab("orders"); setOrderStart((n) => n + 1); } : undefined} /></>;
  return (
    <div className="home">
      <header className="top"><img src="/povu-brand/connect/icons/app/connect-icon-192.png" alt="" /><h1>{t(tabs.find((x) => x.id === tab)!.label)}</h1></header>
      <Offline show={offline} />
      <main className="tab-body">
        {tab === "chats" && <ChatList onOpen={setRoomId} onNew={() => setNewChat(true)} />}
        {tab === "calls" && <section className="panel"><p>{t("calls.soon")}</p></section>}
        {tab === "orders" && (partner ? <Orders key={orderStart} start={orderStart > 0} open={orderStart ? undefined : openOrder} preset={orderStart ? undefined : preset} /> : <ErpPanel text="orders.text" path="/dashboard/sales/orders" />)}
        {tab === "alerts" && !partner && <ErpPanel text="alerts.text" path="/dashboard/notification-center" />}
        {tab === "profile" && <Profile onSignedOut={onSignedOut} />}
      </main>
      <nav className="tabs" aria-label="POVU CONNECT">
        {tabs.map(({ id, icon: Icon, label }) => (
          <button key={id} className={tab === id ? "tab on" : "tab"} aria-current={tab === id ? "page" : undefined} onClick={() => setTab(id)}>
            <Icon width={24} height={24} />{t(label)}
            {id === "chats" && total > 0 && <span className="badge">{total > 99 ? "99+" : total}</span>}
          </button>))}
      </nav>
    </div>
  );
}

const Offline = ({ show }: { show: boolean }) => (show ? <p className="offline" role="status">{t("state.offline")}</p> : null);

export default function App() {
  const [state, setState] = useState<"boot" | "out" | "in">("boot");
  useEffect(() => { resume().then((ok) => setState(ok ? "in" : "out")); }, []);
  return (
    <TooltipProvider>
      {state === "boot" ? <p className="empty">{t("chats.loading")}</p>
        : state === "out" ? <Login onDone={() => setState("in")} />
        : <Home onSignedOut={() => setState("out")} />}
    </TooltipProvider>
  );
}
