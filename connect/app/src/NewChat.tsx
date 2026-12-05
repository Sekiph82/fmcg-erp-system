import { useEffect, useRef, useState } from "react";
import { Avatar, Button, IconButton } from "@vector-im/compound-web";
import BackIcon from "@vector-im/compound-design-tokens/assets/web/icons/chevron-left";
import qrcode from "qrcode-generator";
import { getClient, sdk } from "./matrix";
import { t, useLang } from "./i18n";
import { contactLink, openDM, userFromLink } from "./rooms";

type Person = { user_id: string; display_name?: string };
type Mode = "people" | "group" | "code" | "scan";

/** Camera QR scanning with the browser's own BarcodeDetector (Chrome on Android); no extra library. */
function Scanner({ onUser }: { onUser: (id: string) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const cb = useRef(onUser); cb.current = onUser;
  const [msg, setMsg] = useState("");
  useEffect(() => {
    const BD = (window as unknown as { BarcodeDetector?: new (o: object) => { detect(v: HTMLVideoElement): Promise<{ rawValue: string }[]> } }).BarcodeDetector;
    if (!BD) { setMsg(t("new.scanUnsupported")); return; }
    let stream: MediaStream | undefined, timer = 0, live = true;
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } }).then(async (s) => {
      stream = s;
      if (!live || !video.current) return;
      video.current.srcObject = s; await video.current.play();
      const det = new BD({ formats: ["qr_code"] });
      const tick = async () => {
        if (!live || !video.current) return;
        const hit = (await det.detect(video.current).catch(() => []))[0]?.rawValue;
        if (hit) { const id = userFromLink(hit); if (id) { cb.current(id); return; } setMsg(t("new.scanBad")); }
        timer = window.setTimeout(tick, 400);
      };
      tick();
    }).catch(() => setMsg(t("new.cameraDenied")));
    return () => { live = false; clearTimeout(timer); stream?.getTracks().forEach((tr) => tr.stop()); };
  }, []);
  return <div className="scan">{msg ? <p className="muted">{msg}</p> : <video ref={video} muted playsInline className="scan-video" />}</div>;
}

export default function NewChat({ onOpen, onClose }: { onOpen: (roomId: string) => void; onClose: () => void }) {
  useLang();
  const c = getClient()!;
  const [mode, setMode] = useState<Mode>("people");
  const [q, setQ] = useState("");
  const [found, setFound] = useState<Person[]>([]);
  const [picked, setPicked] = useState<Person[]>([]);
  const [name, setName] = useState("");
  const [privateGroup, setPrivateGroup] = useState(true);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    const term = q.trim();
    if (!term) { setFound([]); return; }
    const h = setTimeout(() => c.searchUserDirectory({ term, limit: 20 })
      .then((r) => setFound(r.results.filter((p) => p.user_id !== c.getUserId()))).catch(() => setErr(t("error.generic"))), 250);
    return () => clearTimeout(h);
  }, [q]);

  const run = async (f: () => Promise<string>) => {
    setBusy(true); setErr("");
    try { onOpen(await f()); } catch (x) { console.warn(x); setErr(t("error.generic")); } finally { setBusy(false); }
  };
  const chatWith = (id: string) => run(() => openDM(id));
  const createGroup = () => run(async () => (await c.createRoom({
    name: name.trim(), preset: sdk.Preset.PrivateChat, invite: picked.map((p) => p.user_id),
    initial_state: privateGroup ? [{ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } }] : [],
    // M55.S01.T001: every member may join a call (MatrixRTC membership); the rest are Synapse's defaults for this preset
    power_level_content_override: { events: { "m.room.name": 50, "m.room.avatar": 50, "m.room.canonical_alias": 50, "m.room.power_levels": 100,
      "m.room.history_visibility": 100, "m.room.encryption": 100, "m.room.tombstone": 100, "m.room.server_acl": 100,
      "org.matrix.msc3401.call.member": 0 } },
  })).room_id);

  const person = (p: Person, onClick: () => void, on = false) => (
    <li key={p.user_id}>
      <button className={on ? "chat-row on" : "chat-row"} onClick={onClick} disabled={busy}>
        <Avatar id={p.user_id} name={p.display_name || "…"} size="40px" />
        <span className="chat-main"><span className="chat-name">{p.display_name || "…"}</span></span>
        {on && <span aria-hidden>✓</span>}
      </button>
    </li>
  );

  let qr = "";
  if (mode === "code") { const g = qrcode(0, "M"); g.addData(contactLink(c.getUserId()!)); g.make(); qr = g.createDataURL(6, 2); }

  return (
    <section className="convo">
      <header className="convo-head">
        <IconButton onClick={onClose} tooltip={t("chat.back")} aria-label={t("chat.back")}><BackIcon /></IconButton>
        <span className="convo-title"><span className="chat-name">{t("new.title")}</span></span>
      </header>
      <nav className="segments" aria-label={t("new.title")}>
        {(["people", "group", "code", "scan"] as Mode[]).map((m) => (
          <button key={m} className={mode === m ? "seg on" : "seg"} aria-pressed={mode === m} onClick={() => { setMode(m); setErr(""); }}>
            {t(m === "people" ? "tab.chats" : m === "group" ? "new.group" : m === "code" ? "new.myCode" : "new.scan")}
          </button>))}
      </nav>
      <div className="tab-body">
        {err && <p role="alert" className="error inline">{err}</p>}
        {(mode === "people" || mode === "group") && <>
          {mode === "group" && <div className="panel">
            <label>{t("new.groupName")}<input value={name} onChange={(e) => setName(e.target.value)} maxLength={80} /></label>
            <label className="check"><input type="checkbox" checked={privateGroup} onChange={(e) => setPrivateGroup(e.target.checked)} />{t("new.private")}</label>
            <Button kind="primary" disabled={busy || !name.trim() || picked.length === 0} onClick={createGroup}>{t("new.create")} ({picked.length})</Button>
          </div>}
          <div className="chats-search"><input type="search" placeholder={t("new.search")} aria-label={t("new.search")} value={q} onChange={(e) => setQ(e.target.value)} /></div>
          {!q.trim() ? <p className="empty">{t("new.hint")}</p> : found.length === 0 ? <p className="empty">{t("new.noPeople")}</p> : (
            <ul className="chat-list">{found.map((p) => mode === "people" ? person(p, () => chatWith(p.user_id))
              : person(p, () => setPicked(picked.some((x) => x.user_id === p.user_id) ? picked.filter((x) => x.user_id !== p.user_id) : [...picked, p]),
                picked.some((x) => x.user_id === p.user_id)))}</ul>)}
        </>}
        {mode === "code" && <div className="panel center"><img src={qr} alt={t("new.myCode")} className="qr" /><p>{t("new.myCodeText")}</p></div>}
        {mode === "scan" && <Scanner onUser={chatWith} />}
      </div>
    </section>
  );
}
