// Phone notifications for POVU CONNECT (M54.S01.T001): the browser subscribes with the ERP's VAPID key, the ERP push gateway keeps the
// subscription (checked with this Matrix session), and Synapse gets an HTTP pusher pointing at that gateway (no content: the
// homeserver sends no message text, the phone shows a generic notice).
import { BASE_URL, getClient } from "./matrix";

const ERP = `${BASE_URL}/erp-api/api/v1/public/matrix-push`;
const GATEWAY = (import.meta.env.VITE_PUSH_GATEWAY_URL as string | undefined)
  ?? "http://host.docker.internal:8000/_matrix/push/v1/notify";   // as Synapse reaches the ERP

export const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

const toBytes = (b64: string) => {
  const s = atob((b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(s, (c) => c.charCodeAt(0));
};
const authed = (path: string, body: unknown) => fetch(`${ERP}/${path}`, {
  method: "POST", headers: { "Content-Type": "application/json", Authorization: `Bearer ${getClient()!.getAccessToken()}` },
  body: JSON.stringify(body),
});

export async function pushOn(): Promise<boolean> {
  if (!pushSupported() || Notification.permission !== "granted") return false;
  const reg = await navigator.serviceWorker.getRegistration();
  const sub = await reg?.pushManager.getSubscription();
  if (!sub) return false;
  const { pushers } = await getClient()!.getPushers();
  return pushers.some((p) => p.pushkey === sub.endpoint);
}

export async function enablePush(lang: string): Promise<void> {
  if ((await Notification.requestPermission()) !== "granted") throw new Error("blocked");
  const reg = await navigator.serviceWorker.register("/sw.js");
  await navigator.serviceWorker.ready;
  const { public_key, app_id } = await (await fetch(`${ERP}/public-key`)).json();
  const sub = (await reg.pushManager.getSubscription())
    ?? (await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: toBytes(public_key) }));
  const r = await authed("register", sub.toJSON());
  if (!r.ok) throw new Error("register " + r.status);
  const { token } = await r.json();
  await getClient()!.setPusher({
    kind: "http", app_id, pushkey: sub.endpoint, app_display_name: "POVU CONNECT", device_display_name: navigator.userAgent.slice(0, 60),
    lang, append: false, data: { url: GATEWAY, povu_token: token } as never,
  });
  // calls: MatrixRTC call notifications push too (this Synapse has no default rule for them) and the ERP gateway sends the call text by
  // their type; in encrypted chats the type is hidden and they push as an ordinary message.
  await getClient()!.addPushRule("global", "override" as never, "povu.connect.call", {
    conditions: [{ kind: "event_match", key: "type", pattern: "*.rtc.notification" }],
    actions: ["notify", { set_tweak: "sound", value: "ring" }],
  } as never).catch(() => undefined);
}

export async function disablePush(): Promise<void> {
  const reg = await navigator.serviceWorker.getRegistration();
  const sub = await reg?.pushManager.getSubscription();
  if (!sub) return;
  const { pushers } = await getClient()!.getPushers();
  for (const p of pushers.filter((x) => x.pushkey === sub.endpoint)) {
    await getClient()!.setPusher({ ...p, kind: null } as never).catch(() => undefined);   // kind null deletes the pusher
  }
  await authed("unregister", { endpoint: sub.endpoint }).catch(() => undefined);
  await sub.unsubscribe();
}
