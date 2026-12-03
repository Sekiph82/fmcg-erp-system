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
      sdk.RoomMemberEvent.Typing, sdk.ClientEvent.AccountData, sdk.MatrixEventEvent.Decrypted, sdk.ClientEvent.Sync] as string[];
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
  return Object.values(dms).some((ids) => ids.includes(r.roomId)) || (r.getJoinedMemberCount() + r.getInvitedMemberCount() <= 2 && !r.name);
};
/** The other person in a DM (for avatar, block, and the chat title). */
export const dmPartner = (r: sdk.Room) => {
  const me = getClient()?.getUserId();
  return r.getMembers().find((m) => m.userId !== me && (m.membership === "join" || m.membership === "invite"));
};
export const roomTitle = (r: sdk.Room) => (isDM(r) ? dmPartner(r)?.name : undefined) || r.name || "…";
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
