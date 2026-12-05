// M55.S01.T001 calls in POVU CONNECT: the upstream Element Call widget (the copy inside the pinned Element Web image, /element/widgets/
// element-call/) runs in this window, hosted through the Matrix widget API (matrix-widget-api, as Element Web does). This file is only the
// host side: it lets the widget act as the signed-in person in this one room (state/room events, delayed leave events, to-device call
// keys, OpenID for the LiveKit token service) and feeds it the room's events. Media, encryption and the call UI are Element Call's.
import { useEffect, useRef, useState } from "react";
import {
  ClientWidgetApi, OpenIDRequestState, Widget, WidgetDriver,
  type Capability, type IOpenIDUpdate, type IRoomEvent, type ISendDelayedEventDetails, type ISendEventDetails, type SimpleObservable,
} from "matrix-widget-api";
import { getClient, sdk } from "./matrix";
import { getLang, t } from "./i18n";

export const CALL_MEMBER = "org.matrix.msc3401.call.member";
export const RTC_NOTIFY = ["org.matrix.msc4075.rtc.notification", "m.rtc.notification", "org.matrix.msc4075.call.notify", "m.call.notify"];

/** People in the room's call right now (non-empty MatrixRTC memberships). */
export function callMembers(room: sdk.Room): string[] {
  return room.currentState.getStateEvents(CALL_MEMBER).filter((e) => Object.keys(e.getContent()).length > 0).map((e) => e.getSender() ?? "");
}

class Driver extends WidgetDriver {
  constructor(private c: sdk.MatrixClient, private roomId: string) { super(); }
  // first-party Element Call from this server's own image, limited to this room: grant what it asks for
  async validateCapabilities(requested: Set<Capability>) { return requested; }
  getKnownRooms() { return [this.roomId]; }
  async sendEvent(type: string, content: unknown, stateKey?: string | null, roomId?: string | null): Promise<ISendEventDetails> {
    const r = roomId ?? this.roomId, c = this.c as never as { sendStateEvent: Function; sendEvent: Function };
    const res = stateKey !== null && stateKey !== undefined ? await c.sendStateEvent(r, type, content, stateKey) : await c.sendEvent(r, type, content);
    return { roomId: r, eventId: res.event_id };
  }
  async sendDelayedEvent(delay: number, type: string, content: unknown, stateKey?: string | null, roomId?: string | null): Promise<ISendDelayedEventDetails> {
    const r = roomId ?? this.roomId, c = this.c as never as { _unstable_sendDelayedStateEvent: Function; _unstable_sendDelayedEvent: Function };
    const res = stateKey !== null && stateKey !== undefined
      ? await c._unstable_sendDelayedStateEvent(r, { delay }, type, content, stateKey)
      : await c._unstable_sendDelayedEvent(r, { delay }, null, type, content);
    return { roomId: r, delayId: res.delay_id };
  }
  // ponytail: sticky (MSC4354) sent as plain room events; this Synapse has no sticky support. Use the sticky API once it does.
  sendStickyEvent(_ms: number, type: string, content: unknown, roomId?: string | null) { return this.sendEvent(type, content, null, roomId); }
  sendDelayedStickyEvent(delay: number, _ms: number, type: string, content: unknown, roomId?: string | null) {
    return this.sendDelayedEvent(delay, type, content, null, roomId);
  }
  async cancelScheduledDelayedEvent(id: string) { await this.c._unstable_cancelScheduledDelayedEvent(id); }
  async restartScheduledDelayedEvent(id: string) { await this.c._unstable_restartScheduledDelayedEvent(id); }
  async sendScheduledDelayedEvent(id: string) { await this.c._unstable_sendScheduledDelayedEvent(id); }
  async sendToDevice(type: string, encrypted: boolean, contentMap: { [userId: string]: { [deviceId: string]: object } }) {
    for (const [userId, devices] of Object.entries(contentMap)) for (const [deviceId, payload] of Object.entries(devices)) {
      const crypto = this.c.getCrypto();
      const batch = encrypted && crypto ? await crypto.encryptToDeviceMessages(type, [{ userId, deviceId }], payload as never)
        : { eventType: type, batch: [{ userId, deviceId, payload: payload as never }] };
      await this.c.queueToDevice(batch);
    }
  }
  private timeline(roomId: string, type: string, msgtype: string | undefined, stateKey: string | undefined, limit: number, since?: string) {
    const out: IRoomEvent[] = [];
    for (const ev of [...(this.c.getRoom(roomId)?.getLiveTimeline().getEvents() ?? [])].reverse()) {
      if (out.length >= limit || ev.getId() === since) break;
      if (ev.getType() !== type || (msgtype && ev.getContent().msgtype !== msgtype) || (stateKey !== undefined && ev.getStateKey() !== stateKey)) continue;
      out.push(ev.getEffectiveEvent() as IRoomEvent);
    }
    return out;
  }
  private state(roomId: string, type: string, stateKey: string | undefined) {
    const st = this.c.getRoom(roomId)?.currentState;
    const evs = !st ? [] : stateKey === undefined ? st.getStateEvents(type) : [st.getStateEvents(type, stateKey)].filter(Boolean) as sdk.MatrixEvent[];
    return evs.map((e) => e.getEffectiveEvent() as IRoomEvent);
  }
  async readRoomTimeline(roomId: string, type: string, msgtype: string | undefined, stateKey: string | undefined, limit: number, since?: string) {
    return this.timeline(roomId, type, msgtype, stateKey, limit, since);
  }
  async readRoomState(roomId: string, type: string, stateKey: string | undefined) { return this.state(roomId, type, stateKey); }
  async readRoomEvents(type: string, msgtype: string | undefined, limit: number, roomIds?: string[] | null, since?: string) {
    return this.timeline(roomIds?.[0] ?? this.roomId, type, msgtype, undefined, limit, since);
  }
  async readStateEvents(type: string, stateKey: string | undefined, _limit: number, roomIds?: string[] | null) {
    return this.state(roomIds?.[0] ?? this.roomId, type, stateKey);
  }
  async readStickyEvents() { return []; }
  async getRtcTransports() {   // where calls run: this homeserver's MSC4143 answer (the LiveKit token service)
    const r = await this.c.http.authedRequest<{ rtc_transports: never[] }>(sdk.Method.Get, "/rtc/transports", undefined, undefined,
      { prefix: "/_matrix/client/unstable/org.matrix.msc4143" });
    return { rtc_transports: r.rtc_transports ?? [] };
  }
  askOpenID(observer: SimpleObservable<IOpenIDUpdate>) {
    this.c.getOpenIdToken().then((token) => observer.update({ state: OpenIDRequestState.Allowed, token }),
      () => observer.update({ state: OpenIDRequestState.Blocked }));
  }
}

const ACTIONS = ["io.element.join", "io.element.device_mute", "io.element.tile_layout", "io.element.spotlight_layout", "set_always_on_screen"];

export default function Call({ roomId, video, onClose }: { roomId: string; video: boolean; onClose: () => void }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const c = getClient()!;
  const room = c.getRoom(roomId)!;
  const id = useRef(`povu-call-${crypto.randomUUID()}`).current;
  const [noMedia, setNoMedia] = useState(false);
  useEffect(() => {   // Element Call joins without media when the browser refuses it, silently: ask once here (same site) and say so
    navigator.mediaDevices?.getUserMedia({ audio: true, video })
      .then((s) => s.getTracks().forEach((tr) => tr.stop()), () => setNoMedia(true));
  }, [video]);
  const url = useRef("");   // fixed at open: a later re-render (call memberships changing) must not reload the call
  if (!url.current) {
    const params = new URLSearchParams({
      userId: c.getSafeUserId(), deviceId: c.getDeviceId() ?? "", roomId, baseUrl: c.baseUrl, lang: getLang(), theme: "light",
      intent: callMembers(room).length > 0 ? "join_existing" : "start_call",
      sendNotificationType: room.getJoinedMemberCount() <= 2 ? "ring" : "notification", skipLobby: "true", preload: "false",
      hideHeader: "true", confineToRoom: "true", appPrompt: "false",
    });
    if (!video) params.set("callIntent", "audio");
    if (room.hasEncryptionStateEvent()) params.set("perParticipantE2EE", "true");   // encrypted chat: encrypted media, keys over to-device
    url.current = `${window.location.origin}/element/widgets/element-call/?widgetId=${id}&parentUrl=${encodeURIComponent(window.location.origin + "/")}#?${params}`;
  }

  useEffect(() => {
    const drv = new Driver(c, roomId);
    const api = new ClientWidgetApi(new Widget({ id, creatorUserId: c.getSafeUserId(), type: "m.call", url: url.current, waitForIframeLoad: false }), frame.current!, drv);
    api.setViewedRoomId(roomId);   // the call's room: its events and state reach the widget
    const done = (ev: CustomEvent) => { ev.preventDefault(); api.transport.reply(ev.detail, {}); onClose(); };
    const ok = (ev: CustomEvent) => { ev.preventDefault(); api.transport.reply(ev.detail, {}); };
    api.on("action:im.vector.hangup", done);
    api.on("action:io.element.close", done);
    for (const a of ACTIONS) api.on(`action:${a}`, ok);
    const feed = (ev: sdk.MatrixEvent) => {
      if (ev.getRoomId() !== roomId) return;
      const go = () => { if (!ev.isDecryptionFailure()) api.feedEvent(ev.getEffectiveEvent() as IRoomEvent).catch(() => {}); };
      if (ev.isBeingDecrypted() || ev.shouldAttemptDecryption()) ev.once(sdk.MatrixEventEvent.Decrypted, go); else go();
    };
    const onTimeline = (ev: sdk.MatrixEvent, _r: sdk.Room | undefined, _start?: boolean, _removed?: boolean, data?: { liveEvent?: boolean }) => { if (data?.liveEvent !== false) feed(ev); };
    const onState = (ev: sdk.MatrixEvent) => {
      if (ev.getRoomId() === roomId) api.feedStateUpdate(ev.getEffectiveEvent() as IRoomEvent).catch(() => {});
    };
    const onToDevice = (ev: sdk.MatrixEvent) => api.feedToDevice(ev.getEffectiveEvent() as never, ev.isEncrypted()).catch(() => {});
    c.on(sdk.RoomEvent.Timeline, onTimeline);
    c.on(sdk.RoomStateEvent.Events, onState);
    c.on(sdk.ClientEvent.ToDeviceEvent, onToDevice);
    return () => {
      c.off(sdk.RoomEvent.Timeline, onTimeline);
      c.off(sdk.RoomStateEvent.Events, onState);
      c.off(sdk.ClientEvent.ToDeviceEvent, onToDevice);
      api.stop();
    };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="call" role="dialog" aria-label={room.name}>
      <iframe ref={frame} src={url.current} title="POVU CONNECT call" allow="camera; microphone; display-capture; autoplay; clipboard-write" />
      {noMedia && <p className="no-media" role="alert">{t("call.noMedia")}</p>}
    </div>
  );
}
