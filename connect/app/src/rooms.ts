// Room list and timeline state for the UI. People see display names only, never Matrix IDs.
import { useEffect, useReducer } from "react";
import { getClient, sdk } from "./matrix";

export const PIN = "m.favourite";
export const ARCHIVE = "u.povu.archived";

/** Re-render on any client change that affects what the screen shows. */
export function useClientTick(): void {
  const [, bump] = useReducer((x: number) => x + 1, 0);
  useEffect(() => {
    const c = getClient();
    if (!c) return;
    const evs = [sdk.ClientEvent.Room, sdk.ClientEvent.DeleteRoom, sdk.RoomEvent.Timeline, sdk.RoomEvent.Receipt, sdk.RoomEvent.Name,
      sdk.RoomEvent.Tags, sdk.RoomEvent.MyMembership, sdk.RoomEvent.LocalEchoUpdated, sdk.RoomEvent.Redaction, sdk.RoomEvent.UnreadNotifications,
      sdk.RoomMemberEvent.Typing, sdk.ClientEvent.AccountData, sdk.MatrixEventEvent.Decrypted, sdk.ClientEvent.Sync, PROFILE] as string[];
    let raf = 0;
    const on = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(bump); };
    evs.forEach((e) => c.on(e as never, on as never));
    return () => { cancelAnimationFrame(raf); evs.forEach((e) => c.off(e as never, on as never)); };
  }, []);
}

const TEXT_TYPES = new Set(["m.room.message", "m.room.encrypted", "m.sticker"]);
export const lastMessage = (r: sdk.Room) => [...r.getLiveTimeline().getEvents()].reverse().find((e) => TEXT_TYPES.has(e.getType()) && !e.isRelation("m.replace"));
export const lastActive = (r: sdk.Room) => lastMessage(r)?.getTs() ?? r.getLastActiveTimestamp() ?? 0;
export const hasTag = (r: sdk.Room, tag: string) => !!r.tags?.[tag];
export const isDM = (r: sdk.Room) => {
  const c = getClient();
  const dms = (c?.getAccountData(sdk.EventType.Direct)?.getContent() ?? {}) as Record<string, string[]>;
  // m.direct, or invited as a DM (is_direct), or an unnamed room of two (r.name is always computed, so check the state event)
  return Object.values(dms).some((ids) => ids.includes(r.roomId)) || !!r.getDMInviter()
    || (r.getJoinedMemberCount() + r.getInvitedMemberCount() <= 2 && !r.currentState.getStateEvents("m.room.name", ""));
};
/** The other person in a DM (avatar, block, title). Uses the room summary (heroes), so it works with lazy-loaded members. */
export const dmPartnerId = (r: sdk.Room): string | undefined => {
  const me = getClient()?.getUserId();
  const id = r.getDMInviter() ?? r.guessDMUserId();
  return id && id !== me ? id : undefined;
};

// People are shown by display name only, never by Matrix ID; missing names are fetched once from the profile API.
const PROFILE = "povu.profile";
const names = new Map<string, string>();
export function nameOf(userId: string, member?: sdk.RoomMember | null): string {
  const raw = member?.rawDisplayName;
  if (raw && raw !== userId && !raw.startsWith("@")) return raw;
  if (names.has(userId)) return names.get(userId) || "…";
  names.set(userId, "");
  const c = getClient();
  c?.getProfileInfo(userId).then((p) => { names.set(userId, p.displayname || ""); (c.emit as (e: string) => boolean).call(c, PROFILE); }).catch(() => {});
  return "…";
}
export const roomTitle = (r: sdk.Room): string => {
  const pid = isDM(r) ? dmPartnerId(r) : undefined;
  if (pid) return nameOf(pid, r.getMember(pid));
  return r.name && !r.name.startsWith("@") ? r.name : "…";
};
export const unread = (r: sdk.Room) => r.getUnreadNotificationCount(sdk.NotificationCountType.Total) || 0;
export const highlight = (r: sdk.Room) => r.getUnreadNotificationCount(sdk.NotificationCountType.Highlight) || 0;

export function preview(e: sdk.MatrixEvent | undefined, labels: { photo: string; voice: string; file: string; deleted: string; locked: string }): string {
  if (!e) return "";
  if (e.isRedacted()) return labels.deleted;
  if (e.isDecryptionFailure() || e.getType() === "m.room.encrypted") return labels.locked;
  const c = e.getContent();
  if (c.msgtype === "m.image") return "📷 " + labels.photo;
  if (c.msgtype === "m.audio") return "🎤 " + labels.voice;
  if (c.msgtype === "m.file" || c.msgtype === "m.video") return "📎 " + (c.body || labels.file);
  return String(c.body ?? "");
}

export function timeLabel(ts: number): string {
  if (!ts) return "";
  const d = new Date(ts), now = new Date();
  if (d.toDateString() === now.toDateString()) return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (d.toDateString() === y.toDateString()) return d.toLocaleDateString([], { weekday: "short" });
  return d.toLocaleDateString([], { day: "numeric", month: "short" });
}

/** Mute = a room-specific push rule with no actions (what Element writes too). */
export const isMuted = (roomId: string) => {
  const rules = getClient()?.pushRules?.global?.room ?? [];
  return rules.some((r) => r.rule_id === roomId && (r.actions ?? []).length === 0);
};
export async function setMuted(roomId: string, mute: boolean) {
  const c = getClient()!;
  if (mute) await c.addPushRule("global", sdk.PushRuleKind.RoomSpecific, roomId, { actions: [] });
  else await c.deletePushRule("global", sdk.PushRuleKind.RoomSpecific, roomId);
  c.pushRules = await c.getPushRules();
}

/** Open the direct chat with a person: reuse the existing one (m.direct), else create a private (encrypted) one. */
export async function openDM(userId: string): Promise<string> {
  const c = getClient()!;
  const dms = (c.getAccountData(sdk.EventType.Direct)?.getContent() ?? {}) as Record<string, string[]>;
  const live = (id: string) => ["join", "invite"].includes(c.getRoom(id)?.getMyMembership() ?? "");
  // m.direct first; a DM someone else started may not be in my m.direct yet, so also match a joined 1:1 room with that person
  const existing = (dms[userId] ?? []).find(live)
    ?? c.getRooms().find((r) => live(r.roomId) && isDM(r) && dmPartnerId(r) === userId)?.roomId;
  if (existing) return existing;
  const { room_id } = await c.createRoom({ is_direct: true, invite: [userId], preset: sdk.Preset.TrustedPrivateChat,
    initial_state: [{ type: "m.room.encryption", state_key: "", content: { algorithm: "m.megolm.v1.aes-sha2" } }] });
  await c.setAccountData(sdk.EventType.Direct, { ...dms, [userId]: [...(dms[userId] ?? []), room_id] } as never);
  return room_id;
}

/** POVU CONNECT contact code: a matrix.to link to the person (the ID is inside the code, never shown on screen). */
export const contactLink = (userId: string) => `https://matrix.to/#/${userId}`;
export function userFromLink(text: string): string | null {
  const m = /^https:\/\/matrix\.to\/#\/(@[^/?]+)/.exec(text.trim());
  const id = m ? decodeURIComponent(m[1]) : "";
  return /^@[a-z0-9._=\-/+]+:[a-z0-9.\-]+(:\d+)?$/i.test(id) ? id : null;
}
