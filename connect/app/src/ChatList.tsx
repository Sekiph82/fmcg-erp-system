import { useMemo, useState } from "react";
import { Button, UnreadCounter } from "@vector-im/compound-web";
import PinIcon from "@vector-im/compound-design-tokens/assets/web/icons/pin-solid";
import MuteIcon from "@vector-im/compound-design-tokens/assets/web/icons/notifications-off";
import NewIcon from "@vector-im/compound-design-tokens/assets/web/icons/chat-new";
import { getClient, sdk } from "./matrix";
import { t, useLang } from "./i18n";
import RoomAvatar from "./RoomAvatar";
import { ARCHIVE, PIN, hasTag, highlight, isMuted, lastActive, lastMessage, preview, roomTitle, timeLabel, unread, useClientTick } from "./rooms";

export default function ChatList({ onOpen, onNew }: { onOpen: (roomId: string) => void; onNew: () => void }) {
  useLang(); useClientTick();
  const [q, setQ] = useState("");
  const [showArchived, setShowArchived] = useState(false);
  const c = getClient()!;
  const labels = { photo: t("chat.photo"), voice: t("chat.voiceNote"), file: t("chat.file"), deleted: t("chat.deleted"), locked: t("chat.undecryptable") };

  const rooms = c.getRooms().filter((r) => ["join", "invite"].includes(r.getMyMembership()) && !r.isSpaceRoom());
  const invites = rooms.filter((r) => r.getMyMembership() === "invite");
  const joined = rooms.filter((r) => r.getMyMembership() === "join");
  const needle = q.trim().toLowerCase();
  const visible = useMemo(() => joined
    .filter((r) => !needle || roomTitle(r).toLowerCase().includes(needle))
    .sort((a, b) => Number(hasTag(b, PIN)) - Number(hasTag(a, PIN)) || lastActive(b) - lastActive(a)),
  // eslint-disable-next-line react-hooks/exhaustive-deps
  [joined.length, needle, ...joined.map((r) => lastActive(r))]);
  const active = visible.filter((r) => !hasTag(r, ARCHIVE));
  const archived = visible.filter((r) => hasTag(r, ARCHIVE));

  const row = (r: sdk.Room) => {
    const n = unread(r), last = lastMessage(r);
    return (
      <li key={r.roomId}>
        <button className="chat-row" onClick={() => onOpen(r.roomId)}>
          <RoomAvatar room={r} />
          <span className="chat-main">
            <span className="chat-top"><span className="chat-name">{roomTitle(r)}</span><span className="chat-time">{timeLabel(lastActive(r))}</span></span>
            <span className="chat-bottom">
              <span className="chat-preview">{preview(last, labels)}</span>
              {hasTag(r, PIN) && <PinIcon className="chat-flag" aria-label={t("chats.pinned")} />}
              {isMuted(r.roomId) && <MuteIcon className="chat-flag" aria-label={t("chat.mute")} />}
              {n > 0 && <UnreadCounter count={n} className={highlight(r) ? "unread hl" : "unread"} />}
            </span>
          </span>
        </button>
      </li>
    );
  };

  return (
    <section className="chats">
      <form className="chats-search" onSubmit={(e) => e.preventDefault()}>
        <input type="search" name="q" placeholder={t("chats.search")} aria-label={t("chats.search")} value={q} onChange={(e) => setQ(e.target.value)} />
      </form>
      {invites.length > 0 && <ul className="chat-list">{invites.map((r) => (
        <li key={r.roomId} className="invite">
          <RoomAvatar room={r} />
          <span className="chat-main"><span className="chat-name">{roomTitle(r)}</span><span className="chat-preview">{t("chats.invite")}</span></span>
          <span className="invite-actions">
            <Button size="md" kind="primary" onClick={() => c.joinRoom(r.roomId)}>{t("chats.accept")}</Button>
            <Button size="md" kind="secondary" onClick={() => c.leave(r.roomId)}>{t("chats.decline")}</Button>
          </span>
        </li>))}</ul>}
      {!c.isInitialSyncComplete() ? <p className="empty">{t("chats.loading")}</p>
        : active.length === 0 && archived.length === 0 ? <p className="empty">{needle ? t("chats.noMatch") : t("chats.empty")}</p>
        : <ul className="chat-list">{active.map(row)}</ul>}
      {archived.length > 0 && <>
        <button className="archived-toggle" onClick={() => setShowArchived(!showArchived)}>
          {showArchived ? t("chats.hideArchived") : t("chats.showArchived")} ({archived.length})
        </button>
        {showArchived && <ul className="chat-list archived">{archived.map(row)}</ul>}
      </>}
      <button className="fab" onClick={onNew} aria-label={t("new.title")}><NewIcon width={26} height={26} /></button>
    </section>
  );
}
