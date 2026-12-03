// Matrix session for POVU CONNECT: one MatrixClient (pinned matrix-js-sdk), Rust crypto for private chats, authenticated media.
import * as sdk from "matrix-js-sdk";
import { logger } from "matrix-js-sdk/lib/logger.js";

(logger as unknown as { setLevel(l: string): void }).setLevel("warn");
const KEY = "povu.connect.session";
export const BASE_URL = window.location.origin;   // the CONNECT proxy serves the app and /_matrix on one origin

type Session = { userId: string; deviceId: string; accessToken: string };
let client: sdk.MatrixClient | null = null;

export const getClient = () => client;

export async function login(username: string, password: string): Promise<void> {
  const tmp = sdk.createClient({ baseUrl: BASE_URL });
  const r = await tmp.loginRequest({ type: "m.login.password", identifier: { type: "m.id.user", user: username }, password,
    initial_device_display_name: "POVU CONNECT" });
  const s: Session = { userId: r.user_id, deviceId: r.device_id, accessToken: r.access_token };
  localStorage.setItem(KEY, JSON.stringify(s));
  await start(s);
}

export async function resume(): Promise<boolean> {
  const raw = localStorage.getItem(KEY);
  if (!raw) return false;
  try { await start(JSON.parse(raw) as Session); return true; }
  catch { localStorage.removeItem(KEY); return false; }
}

async function start(s: Session): Promise<void> {
  client = sdk.createClient({ baseUrl: BASE_URL, ...s, timelineSupport: true });
  try {   // private (encrypted) chats; the store lives in this browser's IndexedDB
    await client.initRustCrypto({ cryptoDatabasePrefix: `povu-connect-${s.deviceId}` });
  } catch (e) {
    console.warn("crypto unavailable on this device", e);
  }
  await client.startClient({ initialSyncLimit: 30, lazyLoadMembers: true });
  await new Promise<void>((resolve, reject) => {
    const on = (state: sdk.SyncState) => {
      if (state === sdk.SyncState.Prepared || state === sdk.SyncState.Syncing) { client?.off(sdk.ClientEvent.Sync, on); resolve(); }
      if (state === sdk.SyncState.Error && !client?.isInitialSyncComplete()) {
        client?.off(sdk.ClientEvent.Sync, on); reject(new Error("sync failed"));
      }
    };
    client!.on(sdk.ClientEvent.Sync, on);
  });
}

export async function logout(): Promise<void> {
  const c = client;
  client = null;
  localStorage.removeItem(KEY);
  if (!c) return;
  c.stopClient();
  try { await c.logout(true); } catch { /* token already gone */ }
  try { await c.clearStores(); } catch { /* best effort */ }
}

// Authenticated media (Matrix v1.11): fetch with the access token, hand the page a blob URL.
const mediaCache = new Map<string, Promise<string>>();
export function mediaUrl(mxc: string | undefined, thumb?: { w: number; h: number }): Promise<string> | null {
  if (!client || !mxc?.startsWith("mxc://")) return null;
  const key = mxc + (thumb ? `@${thumb.w}x${thumb.h}` : "");
  if (!mediaCache.has(key)) {
    const url = thumb ? client.mxcUrlToHttp(mxc, thumb.w, thumb.h, "crop", false, true, true) : client.mxcUrlToHttp(mxc, undefined, undefined, undefined, false, true, true);
    const tok = client.getAccessToken();
    mediaCache.set(key, url ? fetch(url, { headers: { Authorization: `Bearer ${tok}` } })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status))))).then((b) => URL.createObjectURL(b)) : Promise.reject(new Error("no url")));
  }
  return mediaCache.get(key)!;
}

// Attachments in private (encrypted) rooms are encrypted before upload, per the Matrix spec (AES-CTR-256, SHA-256 of the ciphertext).
type EncFile = { url: string; key: JsonWebKey; iv: string; hashes: { sha256: string }; v: "v2" };
const b64 = (u: Uint8Array) => btoa(String.fromCharCode(...u)).replace(/=+$/, "");
const unb64 = (s: string) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(s.length / 4) * 4, "=")), (ch) => ch.charCodeAt(0));

/** Upload a file; returns the content fields (url, or file for an encrypted room). */
export async function uploadFor(room: sdk.Room, file: Blob, name: string): Promise<{ url?: string; file?: EncFile }> {
  const c = client!;
  if (!room.hasEncryptionStateEvent()) return { url: (await c.uploadContent(file, { name, type: file.type })).content_uri };
  const key = await crypto.subtle.generateKey({ name: "AES-CTR", length: 256 }, true, ["encrypt", "decrypt"]);
  const iv = new Uint8Array(16); crypto.getRandomValues(iv.subarray(0, 8));
  const data = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-CTR", counter: iv, length: 64 }, key, await file.arrayBuffer()));
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", data));
  const up = await c.uploadContent(new Blob([data]), { name: "encrypted", type: "application/octet-stream", includeFilename: false });
  return { file: { url: up.content_uri, key: await crypto.subtle.exportKey("jwk", key), iv: b64(iv), hashes: { sha256: b64(hash) }, v: "v2" } };
}

/** Blob URL for a message's media: plain (content.url) or encrypted (content.file, hash checked before decrypting). */
export function mediaFor(content: { url?: string; file?: EncFile; info?: { mimetype?: string } }): Promise<string> | null {
  if (!content.file) return mediaUrl(content.url);
  const f = content.file;
  if (!client || !f.url?.startsWith("mxc://")) return null;
  if (!mediaCache.has(f.url)) {
    const url = client.mxcUrlToHttp(f.url, undefined, undefined, undefined, false, true, true)!;
    mediaCache.set(f.url, (async () => {
      const r = await fetch(url, { headers: { Authorization: `Bearer ${client!.getAccessToken()}` } });
      if (!r.ok) throw new Error(String(r.status));
      const data = await r.arrayBuffer();
      const hash = b64(new Uint8Array(await crypto.subtle.digest("SHA-256", data)));
      if (hash !== f.hashes.sha256.replace(/=+$/, "")) throw new Error("attachment hash mismatch");
      const key = await crypto.subtle.importKey("jwk", f.key, { name: "AES-CTR" }, false, ["decrypt"]);
      const plain = await crypto.subtle.decrypt({ name: "AES-CTR", counter: unb64(f.iv), length: 64 }, key, data);
      return URL.createObjectURL(new Blob([plain], { type: content.info?.mimetype || "application/octet-stream" }));
    })());
  }
  return mediaCache.get(f.url)!;
}

export { sdk };
