import { useEffect, useRef, useState } from "react";
import { Button, IconButton } from "@vector-im/compound-web";
import BackIcon from "@vector-im/compound-design-tokens/assets/web/icons/chevron-left";
import MoreIcon from "@vector-im/compound-design-tokens/assets/web/icons/overflow-horizontal";
import SendIcon from "@vector-im/compound-design-tokens/assets/web/icons/send-solid";
import AttachIcon from "@vector-im/compound-design-tokens/assets/web/icons/attachment";
import CameraIcon from "@vector-im/compound-design-tokens/assets/web/icons/take-photo";
import MicIcon from "@vector-im/compound-design-tokens/assets/web/icons/mic-on";
import StopIcon from "@vector-im/compound-design-tokens/assets/web/icons/stop-solid";
import LockIcon from "@vector-im/compound-design-tokens/assets/web/icons/lock-solid";
import CloseIcon from "@vector-im/compound-design-tokens/assets/web/icons/close";
import SearchIcon from "@vector-im/compound-design-tokens/assets/web/icons/search";
import VoiceCallIcon from "@vector-im/compound-design-tokens/assets/web/icons/voice-call";
import VideoCallIcon from "@vector-im/compound-design-tokens/assets/web/icons/video-call";
import { getClient, mediaFor, sdk, uploadFor } from "./matrix";
import { t, useLang } from "./i18n";
import RoomAvatar from "./RoomAvatar";
import { ARCHIVE, PIN, dmPartnerId, hasTag, isDM, isMuted, nameOf, roomTitle, setMuted, timeLabel, useClientTick } from "./rooms";

// Polls (MSC3381): Element sends the unstable names; the stable ones are read too.
const P_START = ["org.matrix.msc3381.poll.start", "m.poll.start"], P_RESP = ["org.matrix.msc3381.poll.response", "m.poll.response"], P_END = ["org.matrix.msc3381.poll.end", "m.poll.end"];
const SHOWN = new Set(["m.room.message", "m.room.encrypted", "m.sticker", ...P_START]);
type Poll = { question: string; answers: { id: string; text: string }[] };
const txt = (x: Record<string, unknown> | undefined): string =>
  String(x?.["org.matrix.msc1767.text"] ?? (x?.["m.text"] as { body?: string }[] | undefined)?.[0]?.body ?? x?.body ?? "");
const pollOf = (content: sdk.IContent): Poll | undefined => {
  const p = (content["org.matrix.msc3381.poll.start"] ?? content["m.poll"]) as { question?: Record<string, unknown>; answers?: Record<string, unknown>[] } | undefined;
  return p?.answers ? { question: txt(p.question), answers: p.answers.map((a) => ({ id: String(a.id ?? a["m.id"]), text: txt(a) })) } : undefined;
};
const QUICK = ["👍", "❤️", "😂", "🙏", "✅"];
const esc = (x: string) => x.replace(/[&<>"]/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[ch]!);

function Media({ content }: { content: sdk.IContent }) {
  const [src, setSrc] = useState<string>();
  const [bad, setBad] = useState(false);
  useEffect(() => { let live = true; mediaFor(content as Parameters<typeof mediaFor>[0])?.then((u) => live && setSrc(u)).catch(() => live && setBad(true)); return () => { live = false; }; }, [content]);
  if (bad) return <span className="muted">{t("chat.uploadFailed")}</span>;
  if (!src) return <span className="muted">…</span>;
  if (content.msgtype === "m.image") return <img className="msg-img" src={src} alt={content.body || t("chat.photo")} />;
  if (content.msgtype === "m.audio") return <audio controls src={src} aria-label={t("chat.voiceNote")} />;
  if (content.msgtype === "m.video") return <video controls src={src} className="msg-img" />;
  return <a href={src} download={content.body || "file"}>📎 {content.body || t("chat.file")}</a>;
}

export default function Conversation({ roomId, onBack, onOrder, onCall }: { roomId: string; onBack: () => void; onOrder?: () => void; onCall?: (video: boolean) => void }) {
  useLang(); useClientTick();
  const c = getClient()!;
  const me = c.getUserId()!;
  const room = c.getRoom(roomId);
  const [text, setText] = useState("");
  const [replyTo, setReplyTo] = useState<sdk.MatrixEvent>();
  const [editing, setEditing] = useState<sdk.MatrixEvent>();
  const [picked, setPicked] = useState<string>();
  const [menu, setMenu] = useState(false);
  const [err, setErr] = useState("");
  const [rec, setRec] = useState<MediaRecorder>();
  const [note, setNote] = useState("");
  const [forwarding, setForwarding] = useState<sdk.MatrixEvent>();
  const [query, setQuery] = useState<string>();
  const [mentions, setMentions] = useState<Record<string, string>>({});   // "@Display Name" -> user id
  const [thread, setThread] = useState<string>();   // root event id of the open thread
  const [pollForm, setPollForm] = useState<string[]>();   // [question, ...options] while composing a poll
  const endRef = useRef<HTMLDivElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const camRef = useRef<HTMLInputElement>(null);
  const boxRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { if (replyTo || editing) boxRef.current?.focus(); }, [replyTo, editing]);

  const all = room?.getLiveTimeline().getEvents() ?? [];
  const threadOf = (e: sdk.MatrixEvent) => { const r = e.getContent()["m.relates_to"]; return r?.rel_type === "m.thread" ? String(r.event_id) : undefined; };
  const visible = all.filter((e) => SHOWN.has(e.getType()) && !e.isRelation("m.replace"));
  const msgs = thread ? visible.filter((e) => e.getId() === thread || threadOf(e) === thread) : visible.filter((e) => !threadOf(e));
  const last = msgs[msgs.length - 1];
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [last?.getId()]);
  useEffect(() => { if (last && last.getSender() !== me && last.getId()?.startsWith("$")) c.sendReadReceipt(last).catch(() => {}); }, [last?.getId()]);

  if (!room || room.getMyMembership() !== "join") {
    return <section className="convo"><header className="convo-head"><IconButton onClick={onBack} tooltip={t("chat.back")} aria-label={t("chat.back")}><BackIcon /></IconButton></header><p className="empty">{t("error.noAccess")}</p></section>;
  }

  // Reactions: m.annotation events in the timeline, grouped by target and key.
  const reactions = new Map<string, Map<string, sdk.MatrixEvent[]>>();
  for (const e of all) {
    const rel = e.getType() === "m.reaction" && !e.isRedacted() ? e.getContent()["m.relates_to"] : undefined;
    if (!rel?.event_id || !rel.key) continue;
    const byKey = reactions.get(rel.event_id) ?? new Map();
    byKey.set(rel.key, [...(byKey.get(rel.key) ?? []), e]);
    reactions.set(rel.event_id, byKey);
  }
  // Poll votes: each person's latest answer counts; nothing after the creator ends the poll.
  const votes = new Map<string, Map<string, string>>(), ended = new Set<string>();
  for (const e of all) {
    const target = e.getContent()["m.relates_to"]?.event_id as string | undefined;
    if (!target || e.isRedacted() || ended.has(target)) continue;
    if (P_END.includes(e.getType()) && room.findEventById(target)?.getSender() === e.getSender()) ended.add(target);
    if (P_RESP.includes(e.getType())) {
      const c2 = e.getContent();
      const pick = ((c2["org.matrix.msc3381.poll.response"] as { answers?: string[] } | undefined)?.answers ?? (c2["m.selections"] as string[] | undefined))?.[0];
      if (pick) votes.set(target, (votes.get(target) ?? new Map()).set(e.getSender()!, pick));
    }
  }
  const replies = new Map<string, number>();
  for (const e of visible) { const r = threadOf(e); if (r) replies.set(r, (replies.get(r) ?? 0) + 1); }
  const relation = () => {
    if (thread) {
      const inThread = msgs.filter((e) => e.getId() !== thread);
      return { "m.relates_to": { rel_type: "m.thread", event_id: thread, is_falling_back: !replyTo,
        "m.in_reply_to": { event_id: replyTo?.getId() ?? inThread[inThread.length - 1]?.getId() ?? thread } } };
    }
    return replyTo ? { "m.relates_to": { "m.in_reply_to": { event_id: replyTo.getId()! } } } : {};
  };
  const sendPoll = async () => {
    const [question, ...opts] = pollForm!.map((x) => x.trim());
    const answers = opts.filter(Boolean).map((o, i) => ({ id: `a${i}`, "org.matrix.msc1767.text": o }));
    setPollForm(undefined);
    await c.sendEvent(roomId, P_START[0] as never, {
      "org.matrix.msc3381.poll.start": { question: { "org.matrix.msc1767.text": question }, kind: "org.matrix.msc3381.poll.disclosed", max_selections: 1, answers },
      "org.matrix.msc1767.text": [question, ...answers.map((a, i) => `${i + 1}. ${a["org.matrix.msc1767.text"]}`)].join("\n"),
    } as never).catch(fail);
  };
  const vote = (target: string, id: string) => c.sendEvent(roomId, P_RESP[0] as never, {
    "m.relates_to": { rel_type: "m.reference", event_id: target }, "org.matrix.msc3381.poll.response": { answers: [id] } } as never).catch(fail);
  const endPoll = (target: string) => window.confirm(t("poll.endConfirm")) && c.sendEvent(roomId, P_END[0] as never, {
    "m.relates_to": { rel_type: "m.reference", event_id: target }, "org.matrix.msc1767.text": t("poll.ended") } as never).catch(fail);
  const pollView = (e: sdk.MatrixEvent, poll: Poll) => {
    const id = e.getId()!, v = votes.get(id) ?? new Map<string, string>(), done = ended.has(id), mineVote = v.get(me);
    const count = (a: string) => [...v.values()].filter((x) => x === a).length;
    return (
      <span className="poll">
        <strong>📊 {poll.question}</strong>
        {poll.answers.map((a) => (
          <button key={a.id} className={mineVote === a.id ? "poll-opt mine" : "poll-opt"} disabled={done} aria-pressed={mineVote === a.id}
            onClick={(ev) => { ev.stopPropagation(); vote(id, a.id); }}>
            <span>{a.text}</span><span className="muted">{count(a.id)}</span>
            <span className="poll-bar" style={{ width: v.size ? `${(100 * count(a.id)) / v.size}%` : 0 }} />
          </button>))}
        <span className="muted">{done ? t("poll.ended") + " · " : ""}{v.size} {t("poll.votes")}</span>
        {!done && e.getSender() === me && <button className="link" onClick={(ev) => { ev.stopPropagation(); endPoll(id); }}>{t("poll.end")}</button>}
      </span>
    );
  };
  const typing = room.getMembers().filter((m) => m.typing && m.userId !== me);
  const encrypted = room.hasEncryptionStateEvent();
  const partner = isDM(room) ? dmPartnerId(room) : undefined;
  const name = (uid: string) => nameOf(uid, room.getMember(uid));
  const fail = (x: unknown) => { console.warn(x); setErr(t("error.generic")); };
  const bodyOf = (e: sdk.MatrixEvent) => String(e.getContent().body ?? "").replace(/^> .*\n\n/s, "");
  const shown = query ? msgs.filter((e) => !e.isRedacted() && bodyOf(e).toLowerCase().includes(query.toLowerCase())) : msgs;
  const at = /(?:^|\s)@([^\s@]*)$/.exec(text);
  const suggest = at ? room.getJoinedMembers().filter((m) => m.userId !== me && name(m.userId).toLowerCase().includes(at[1].toLowerCase())).slice(0, 5) : [];
  const mention = (m: sdk.RoomMember) => {
    const label = "@" + name(m.userId);
    setText(text.slice(0, text.length - at![1].length - 1) + label + " ");
    setMentions({ ...mentions, [label]: m.userId });
    boxRef.current?.focus();
  };
  const forwardTo = async (target: sdk.Room) => {
    const { "m.relates_to": _r, "m.new_content": _n, "m.mentions": _m, ...content } = forwarding!.getContent();
    if (content.file && !target.hasEncryptionStateEvent()) { setErr(t("chat.forwardPrivate")); return; }   // never hand a private file's key to a server-readable chat
    setForwarding(undefined);
    try { await c.sendMessage(target.roomId, content as never); setErr(""); setNote(t("chat.forwarded")); } catch (x) { fail(x); }
  };

  const toggleReaction = (target: string, key: string) => {
    const mine = reactions.get(target)?.get(key)?.find((e) => e.getSender() === me);
    (mine ? c.redactEvent(roomId, mine.getId()!) : c.sendEvent(roomId, "m.reaction" as never, { "m.relates_to": { rel_type: "m.annotation", event_id: target, key } } as never)).catch(fail);
    setPicked(undefined);
  };

  const send = async () => {
    const body = text.trim();
    if (!body) return;
    setText(""); setErr(""); setNote("");
    const used = Object.entries(mentions).filter(([label]) => body.includes(label));
    const tagged = used.length ? {
      "m.mentions": { user_ids: [...new Set(used.map(([, id]) => id))] }, format: "org.matrix.custom.html",
      formatted_body: used.reduce((h, [label, id]) => h.split(esc(label)).join(`<a href="https://matrix.to/#/${esc(id)}">${esc(label)}</a>`), esc(body)).replace(/\n/g, "<br>"),
    } : {};
    setMentions({});
    c.sendTyping(roomId, false, 0).catch(() => {});
    try {
      if (editing) {
        await c.sendMessage(roomId, { msgtype: "m.text", body: "* " + body, "m.new_content": { msgtype: "m.text", body }, "m.relates_to": { rel_type: "m.replace", event_id: editing.getId()! } } as never);
      } else {
        await c.sendMessage(roomId, { msgtype: "m.text", body, ...tagged, ...relation() } as never);
      }
    } catch (x) { fail(x); }
    setEditing(undefined); setReplyTo(undefined);
  };

  const sendFile = async (file: File | Blob, name: string, msgtype: string, extra: object = {}) => {
    setErr("");
    try {
      const where = await uploadFor(room, file, name);
      await c.sendMessage(roomId, { msgtype, body: name, info: { mimetype: file.type, size: file.size }, ...where, ...extra, ...(thread ? relation() : {}) } as never);
    } catch (x) { console.warn(x); setErr(t("chat.uploadFailed")); }
  };
  const onFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]; e.target.value = "";
    if (f) sendFile(f, f.name, f.type.startsWith("image/") ? "m.image" : f.type.startsWith("video/") ? "m.video" : f.type.startsWith("audio/") ? "m.audio" : "m.file");
  };

  const voice = async () => {
    if (rec) { rec.stop(); setRec(undefined); return; }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const r = new MediaRecorder(stream);
      const chunks: Blob[] = []; const started = Date.now();
      r.ondataavailable = (ev) => chunks.push(ev.data);
      r.onstop = () => {
        stream.getTracks().forEach((tr) => tr.stop());
        const blob = new Blob(chunks, { type: r.mimeType || "audio/webm" });
        sendFile(blob, t("chat.voiceNote"), "m.audio", { "org.matrix.msc3245.voice": {}, "org.matrix.msc1767.audio": { duration: Date.now() - started } });
      };
      r.start(); setRec(r);
    } catch { setErr(t("chat.micDenied")); }
  };

  const toggleTag = (tag: string) => (hasTag(room, tag) ? c.deleteRoomTag(roomId, tag) : c.setRoomTag(roomId, tag, {})).catch(fail);
  const block = async () => {
    if (!partner) return;
    await c.setIgnoredUsers([...new Set([...c.getIgnoredUsers(), partner])]).catch(fail);
    setMenu(false); onBack();
  };

  const status = (e: sdk.MatrixEvent) => {
    if (e.getSender() !== me) return null;
    if (e.status === sdk.EventStatus.NOT_SENT) return <button className="msg-status failed" onClick={() => c.resendEvent(e, room).catch(fail)}>{t("chat.failed")}</button>;
    if (e.status) return <span className="msg-status">{t("chat.sending")}</span>;
    const read = room.getJoinedMembers().some((m) => m.userId !== me && room.hasUserReadEvent(m.userId, e.getId()!));
    return <span className="msg-status">{read ? "✓✓ " + t("chat.read") : "✓ " + t("chat.sent")}</span>;
  };

  const bubble = (e: sdk.MatrixEvent) => {
    const id = e.getId()!, mine = e.getSender() === me, content = e.getContent();
    const rel = content["m.relates_to"];
    const replyId = (rel?.is_falling_back ? undefined : rel?.["m.in_reply_to"]?.event_id) as string | undefined;
    const quoted = replyId ? room.findEventById(replyId) : undefined;
    let body: React.ReactNode;
    if (e.isRedacted()) body = <em className="muted">{t("chat.deleted")}</em>;
    else if (e.isDecryptionFailure() || e.getType() === "m.room.encrypted") body = <em className="muted"><LockIcon width={14} height={14} /> {t("chat.undecryptable")}</em>;
    else if (P_START.includes(e.getType()) && pollOf(content)) body = pollView(e, pollOf(content)!);
    else if (["m.image", "m.audio", "m.video", "m.file"].includes(String(content.msgtype))) body = <Media content={content} />;
    else body = bodyOf(e);
    const forMe = !mine && (content["m.mentions"]?.user_ids ?? []).includes(me);
    const rs = reactions.get(id);
    return (
      <li key={id} className={`msg ${mine ? "mine" : "theirs"} ${picked === id ? "picked" : ""}`}>
        <div className={forMe ? "bubble mention-me" : "bubble"} role="button" tabIndex={0} onClick={() => !e.isRedacted() && setPicked(picked === id ? undefined : id)}>
          {!mine && !partner && <span className="msg-sender">{name(e.getSender()!)}</span>}
          {forMe && <span className="msg-mention">@ {t("chat.mentionsYou")}</span>}
          {quoted && <span className="msg-quote">{name(quoted.getSender()!)}: {String(quoted.getContent().body ?? "").slice(0, 80)}</span>}
          <span className="msg-body">{body}</span>
          <span className="msg-meta">{e.replacingEventId() && !e.isRedacted() ? t("chat.edited") + " · " : ""}{timeLabel(e.getTs())} {status(e)}</span>
        </div>
        {!thread && replies.get(id) && <button className="thread-link" onClick={() => setThread(id)}>💬 {replies.get(id)} {t("thread.replies")}</button>}
        {rs && <span className="reactions">{[...rs].map(([k, list]) => (
          <button key={k} className={list.some((x) => x.getSender() === me) ? "reaction mine" : "reaction"} onClick={() => toggleReaction(id, k)}>{k} {list.length}</button>))}</span>}
        {picked === id && (
          <span className="msg-actions" role="toolbar">
            {QUICK.map((k) => <button key={k} aria-label={t("chat.react") + " " + k} onClick={() => toggleReaction(id, k)}>{k}</button>)}
            <button onClick={() => { setReplyTo(e); setEditing(undefined); setPicked(undefined); }}>{t("chat.reply")}</button>
            {!thread && !threadOf(e) && <button onClick={() => { setThread(id); setReplyTo(undefined); setEditing(undefined); setPicked(undefined); }}>{t("thread.reply")}</button>}
            {!e.isDecryptionFailure() && e.getType() !== "m.room.encrypted" && <button onClick={() => { setForwarding(e); setPicked(undefined); }}>{t("chat.forward")}</button>}
            {mine && content.msgtype === "m.text" && <button onClick={() => { setEditing(e); setReplyTo(undefined); setText(String(content.body ?? "")); setPicked(undefined); }}>{t("chat.edit")}</button>}
            {mine && <button className="danger" onClick={() => { if (window.confirm(t("chat.deleteConfirm"))) c.redactEvent(roomId, id).catch(fail); setPicked(undefined); }}>{t("chat.delete")}</button>}
          </span>
        )}
      </li>
    );
  };

  return (
    <section className="convo">
      <header className="convo-head">
        <IconButton onClick={thread ? () => { setThread(undefined); setReplyTo(undefined); } : onBack} tooltip={t("chat.back")} aria-label={t("chat.back")}><BackIcon /></IconButton>
        <RoomAvatar room={room} size="36px" />
        <span className="convo-title">
          <span className="chat-name">{thread ? `${t("thread.title")} · ${roomTitle(room)}` : roomTitle(room)}</span>
          <span className="convo-sub">{typing.length ? `${typing.map((m) => nameOf(m.userId, m)).join(", ")} ${t("chat.typing")}` : ""}</span>
        </span>
        {onCall && !thread && <IconButton onClick={() => onCall(false)} tooltip={t("call.voice")} aria-label={t("call.voice")}><VoiceCallIcon /></IconButton>}
        {onCall && !thread && <IconButton onClick={() => onCall(true)} tooltip={t("call.video")} aria-label={t("call.video")}><VideoCallIcon /></IconButton>}
        <IconButton onClick={() => setQuery(query === undefined ? "" : undefined)} tooltip={t("chat.search")} aria-label={t("chat.search")}><SearchIcon /></IconButton>
        <IconButton onClick={() => setMenu(!menu)} tooltip={t("chat.more")} aria-label={t("chat.more")}><MoreIcon /></IconButton>
      </header>
      {menu && (
        <ul className="sheet" role="menu">
          {onOrder && <li><button role="menuitem" onClick={() => { setMenu(false); onOrder(); }}>{t("orders.new")}</button></li>}
          <li><button role="menuitem" onClick={() => setMuted(roomId, !isMuted(roomId)).catch(fail)}>{isMuted(roomId) ? t("chat.unmute") : t("chat.mute")}</button></li>
          <li><button role="menuitem" onClick={() => { setPollForm(["", "", ""]); setMenu(false); }}>{t("poll.create")}</button></li>
          <li><button role="menuitem" onClick={() => toggleTag(PIN)}>{hasTag(room, PIN) ? t("chat.unpin") : t("chat.pin")}</button></li>
          <li><button role="menuitem" onClick={() => toggleTag(ARCHIVE)}>{hasTag(room, ARCHIVE) ? t("chat.unarchive") : t("chat.archive")}</button></li>
          {partner && <li><button role="menuitem" className="danger" onClick={block}>{t("chat.block")}</button></li>}
          <li><button role="menuitem" className="danger" onClick={() => { if (window.confirm(t("chat.leaveConfirm"))) c.leave(roomId).then(onBack, fail); }}>{t("chat.leave")}</button></li>
        </ul>
      )}
      {forwarding && (
        <div className="forward" role="dialog" aria-label={t("chat.forwardTo")}>
          <div className="composer-context"><span>{t("chat.forwardTo")}</span><IconButton onClick={() => setForwarding(undefined)} tooltip={t("chat.cancel")} aria-label={t("chat.cancel")}><CloseIcon /></IconButton></div>
          <ul className="sheet">{c.getRooms().filter((r) => r.getMyMembership() === "join" && r.roomId !== roomId).map((r) => (
            <li key={r.roomId}><button onClick={() => forwardTo(r)}>{r.hasEncryptionStateEvent() ? "🔒 " : ""}{roomTitle(r)}</button></li>))}</ul>
        </div>
      )}
      {pollForm && (
        <form className="poll-form" onSubmit={(e) => { e.preventDefault(); sendPoll(); }} aria-label={t("poll.create")}>
          <div className="composer-context"><span>{t("poll.create")}</span><IconButton type="button" onClick={() => setPollForm(undefined)} tooltip={t("chat.cancel")} aria-label={t("chat.cancel")}><CloseIcon /></IconButton></div>
          {pollForm.map((v, i) => (
            <label key={i}>{i ? `${t("poll.option")} ${i}` : t("poll.question")}
              <input value={v} maxLength={i ? 100 : 300} required={i < 3} onChange={(e) => setPollForm(pollForm.map((x, j) => (j === i ? e.target.value : x)))} /></label>))}
          {pollForm.length < 7 && <button type="button" className="link" onClick={() => setPollForm([...pollForm, ""])}>{t("poll.addOption")}</button>}
          <Button size="md" kind="primary" type="submit">{t("poll.send")}</Button>
        </form>
      )}
      {query !== undefined && (
        <div className="convo-search">
          <input type="search" autoFocus value={query} placeholder={t("chat.search")} aria-label={t("chat.search")} onChange={(e) => setQuery(e.target.value)} />
          <span className="muted">{query && !shown.length ? t("chat.noResults") : t("chat.searchHint")}</span>
        </div>
      )}
      <p className="convo-banner">{encrypted ? "🔒 " + t("chat.encrypted") : t("chat.business")}</p>
      <ol className="timeline">
        {all[0]?.getType() !== "m.room.create" && room.getLiveTimeline().getPaginationToken(sdk.EventTimeline.BACKWARDS) && (
          <li className="older"><button onClick={() => c.scrollback(room, 30).catch(fail)}>{t("chat.loadOlder")}</button></li>)}
        {shown.map(bubble)}
        <div ref={endRef} />
      </ol>
      {err && <p role="alert" className="error inline">{err}</p>}
      {note && <p role="status" className="note inline">{note}</p>}
      {suggest.length > 0 && (
        <ul className="sheet mentions" aria-label={t("chat.message")}>{suggest.map((m) => (
          <li key={m.userId}><button type="button" onClick={() => mention(m)}>@{name(m.userId)}</button></li>))}</ul>
      )}
      {(replyTo || editing) && (
        <div className="composer-context">
          <span>{editing ? t("chat.editing") : `${t("chat.replyingTo")} ${name(replyTo!.getSender()!)}`}</span>
          <IconButton onClick={() => { setReplyTo(undefined); setEditing(undefined); if (editing) setText(""); }} tooltip={t("chat.cancel")} aria-label={t("chat.cancel")}><CloseIcon /></IconButton>
        </div>
      )}
      <form className="composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input ref={fileRef} type="file" hidden onChange={onFile} />
        <input ref={camRef} type="file" accept="image/*" capture="environment" hidden onChange={onFile} />
        <IconButton type="button" onClick={() => fileRef.current?.click()} tooltip={t("chat.attach")} aria-label={t("chat.attach")}><AttachIcon /></IconButton>
        <IconButton type="button" onClick={() => camRef.current?.click()} tooltip={t("chat.camera")} aria-label={t("chat.camera")}><CameraIcon /></IconButton>
        <textarea ref={boxRef} rows={1} value={text} placeholder={t("chat.message")} aria-label={t("chat.message")}
          onChange={(e) => { setText(e.target.value); c.sendTyping(roomId, !!e.target.value, 4000).catch(() => {}); }}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && window.matchMedia("(pointer: fine)").matches) { e.preventDefault(); send(); } }} />
        {text.trim()
          ? <IconButton type="submit" tooltip={t("chat.send")} aria-label={t("chat.send")}><SendIcon /></IconButton>
          : <IconButton type="button" onClick={voice} tooltip={rec ? t("chat.stopVoice") : t("chat.voice")} aria-label={rec ? t("chat.stopVoice") : t("chat.voice")} kind={rec ? "primary" : undefined}>{rec ? <StopIcon /> : <MicIcon />}</IconButton>}
      </form>
    </section>
  );
}
