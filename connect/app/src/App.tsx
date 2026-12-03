import { useEffect, useState } from "react";
import { TooltipProvider } from "@vector-im/compound-web";
import ChatIcon from "@vector-im/compound-design-tokens/assets/web/icons/chat";
import CallIcon from "@vector-im/compound-design-tokens/assets/web/icons/voice-call";
import OrdersIcon from "@vector-im/compound-design-tokens/assets/web/icons/document";
import AlertsIcon from "@vector-im/compound-design-tokens/assets/web/icons/notifications";
import ProfileIcon from "@vector-im/compound-design-tokens/assets/web/icons/user-profile";
import { getClient, resume, sdk } from "./matrix";
import { type Key, t, useLang } from "./i18n";
import Login from "./Login";
import ChatList from "./ChatList";
import Conversation from "./Conversation";
import Profile from "./Profile";
import NewChat from "./NewChat";
import { unread, useClientTick } from "./rooms";

// ERP pages open in POVU ERP itself; the ERP decides what this account may see.
const ERP = (import.meta.env.VITE_ERP_URL as string | undefined) ?? "http://localhost:3000";
type Tab = "chats" | "calls" | "orders" | "alerts" | "profile";
const TABS: { id: Tab; icon: typeof ChatIcon; label: Key }[] = [
  { id: "chats", icon: ChatIcon, label: "tab.chats" }, { id: "calls", icon: CallIcon, label: "tab.calls" },
  { id: "orders", icon: OrdersIcon, label: "tab.orders" }, { id: "alerts", icon: AlertsIcon, label: "tab.alerts" },
  { id: "profile", icon: ProfileIcon, label: "tab.profile" },
];

function ErpPanel({ text, path }: { text: Key; path: string }) {
  return <section className="panel"><p>{t(text)}</p><a className="erp-link" href={ERP + path} target="_blank" rel="noopener">{t("erp.open")}</a></section>;
}

function Home({ onSignedOut }: { onSignedOut: () => void }) {
  useLang(); useClientTick();
  const [tab, setTab] = useState<Tab>("chats");
  const [roomId, setRoomId] = useState<string>();
  const [newChat, setNewChat] = useState(false);
  const c = getClient();
  if (!c) return null;   // signed out: App switches to the login screen
  const offline = [sdk.SyncState.Error, sdk.SyncState.Reconnecting].includes(c.getSyncState()!);
  const total = c.getRooms().reduce((n, r) => n + (r.getMyMembership() === "join" ? unread(r) : 0), 0);

  if (newChat) return <NewChat onOpen={(id) => { setNewChat(false); setRoomId(id); }} onClose={() => setNewChat(false)} />;
  if (roomId) return <><Offline show={offline} /><Conversation roomId={roomId} onBack={() => setRoomId(undefined)} /></>;
  return (
    <div className="home">
      <header className="top"><img src="/povu-brand/connect/icons/app/connect-icon-192.png" alt="" /><h1>{t(TABS.find((x) => x.id === tab)!.label)}</h1></header>
      <Offline show={offline} />
      <main className="tab-body">
        {tab === "chats" && <ChatList onOpen={setRoomId} onNew={() => setNewChat(true)} />}
        {tab === "calls" && <section className="panel"><p>{t("calls.soon")}</p></section>}
        {tab === "orders" && <ErpPanel text="orders.text" path="/dashboard/sales/orders" />}
        {tab === "alerts" && <ErpPanel text="alerts.text" path="/dashboard/notification-center" />}
        {tab === "profile" && <Profile onSignedOut={onSignedOut} />}
      </main>
      <nav className="tabs" aria-label="POVU CONNECT">
        {TABS.map(({ id, icon: Icon, label }) => (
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
