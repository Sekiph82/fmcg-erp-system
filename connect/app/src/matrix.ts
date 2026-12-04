// Matrix session for POVU CONNECT: one MatrixClient (pinned matrix-js-sdk), Rust crypto for private chats, authenticated media.
import * as sdk from "matrix-js-sdk";
import { logger } from "matrix-js-sdk/lib/logger.js";
import { decodeRecoveryKey } from "matrix-js-sdk/lib/crypto-api/recovery-key.js";

(logger as unknown as { setLevel(l: string): void }).setLevel("warn");
const KEY = "povu.connect.session";
export const BASE_URL = window.location.origin;   // the CONNECT proxy serves the app and /_matrix on one origin

type Session = { userId: string; deviceId: string; accessToken: string };
let client: sdk.MatrixClient | null = null;
let recoveryKey: Uint8Array<ArrayBuffer> | null = null;   // held in memory only while a backup action runs, never stored

export const getClient = () => client;

export const login = (username: string, password: string) =>
  loginWith({ type: "m.login.password", identifier: { type: "m.id.user", user: username }, password });

/** Single sign-on through the POVU identity provider; Synapse sends the browser back here with ?loginToken=. */
export const ssoUrl = () => `${BASE_URL}/_matrix/client/v3/login/sso/redirect/oidc-povu?redirectUrl=${encodeURIComponent(BASE_URL + "/")}`;

/** Partner (customer/distributor) sign-in with the phone on record in POVU ERP: SMS code -> 2-minute ERP-signed JWT -> Synapse. */
// Supplier contacts (supplier portal users) use the supplier realm's twin routes and become @s-<id> (M54.S02.T001).
async function otp(step: "start" | "verify", body: Record<string, string>, supplier: boolean) {
  const r = await fetch(`${BASE_URL}/erp-api/api/v1/${supplier ? "supplier-self" : "portal-self"}/connect/otp/${step}`,
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!r.ok) throw Object.assign(new Error("otp " + step), { httpStatus: r.status });
  return r.json() as Promise<{ login_token?: string; display_name?: string }>;
}
export const phoneStart = (phone: string, supplier = false) => otp("start", { phone }, supplier);
export async function phoneLogin(phone: string, code: string, supplier = false): Promise<void> {
  const { login_token, display_name } = await otp("verify", { phone, code }, supplier);
  await loginWith({ type: "org.matrix.login.jwt", token: login_token });
  const me = await client!.getProfileInfo(client!.getUserId()!).catch(() => ({ displayname: undefined }));
  if (display_name && (!me.displayname || /^[ps]-/.test(me.displayname))) await client!.setDisplayName(display_name).catch(() => {});
}

async function loginWith(params: Record<string, unknown>): Promise<void> {
  const tmp = sdk.createClient({ baseUrl: BASE_URL });
  const r = await tmp.loginRequest({ ...params, initial_device_display_name: "POVU CONNECT" } as never);
  const s: Session = { userId: r.user_id, deviceId: r.device_id, accessToken: r.access_token };
  localStorage.setItem(KEY, JSON.stringify(s));
  await start(s);
}

export async function resume(): Promise<boolean> {
  const token = new URLSearchParams(window.location.search).get("loginToken");
  if (token) {
    window.history.replaceState(null, "", window.location.pathname);   // single-use token: keep it out of history
    try { await loginWith({ type: "m.login.token", token }); return true; } catch { /* expired or already used: sign in again */ }
  }
  const raw = localStorage.getItem(KEY);
  if (!raw) return false;
  try { await start(JSON.parse(raw) as Session); return true; }
  catch { localStorage.removeItem(KEY); return false; }
}

async function start(s: Session): Promise<void> {
  client = sdk.createClient({ baseUrl: BASE_URL, ...s, timelineSupport: true, cryptoCallbacks: {
    getSecretStorageKey: async ({ keys }) => { const id = Object.keys(keys)[0]; return recoveryKey && id ? [id, recoveryKey] : null; },
  } });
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

// Message backup: private-chat keys are backed up on the server encrypted with a recovery key that only the person holds
// (Matrix secret storage + key backup, done by the SDK's crypto). POVU cannot read the backup or recover a lost key.
export type BackupState = "unavailable" | "off" | "on" | "locked";
export async function backupState(): Promise<BackupState> {
  const cr = client?.getCrypto();
  if (!cr) return "unavailable";
  if (!(await cr.getKeyBackupInfo())) return "off";
  return (await cr.getSessionBackupPrivateKey()) ? "on" : "locked";   // locked: a backup exists, this device cannot read it yet
}

/** Turns backup on; returns the recovery key to show once. The password confirms the person for the key upload. */
export async function setupBackup(password: string): Promise<string> {
  const c = client!, cr = c.getCrypto()!;
  const key = await cr.createRecoveryKeyFromPassphrase();
  recoveryKey = key.privateKey;
  try {
    await cr.bootstrapCrossSigning({ authUploadDeviceSigningKeys: async (make) => {
      try { await make(null); } catch (e) {
        const session = (e as { data?: { session?: string } }).data?.session;
        await make({ type: "m.login.password", identifier: { type: "m.id.user", user: c.getUserId()! }, password, session });
      }
    } });
    await cr.bootstrapSecretStorage({ createSecretStorageKey: async () => key, setupNewSecretStorage: true, setupNewKeyBackup: true });
  } finally { recoveryKey = null; }
  return key.encodedPrivateKey!;
}

/** Unlocks the backup on this device with the recovery key and restores older private messages. */
export async function restoreBackup(encoded: string): Promise<void> {
  const cr = client!.getCrypto()!;
  recoveryKey = decodeRecoveryKey(encoded.trim());   // throws on a mistyped key (checksum)
  try {
    await cr.bootstrapCrossSigning({});   // takes this person's signing keys from secret storage: this device becomes trusted
    await cr.loadSessionBackupPrivateKeyFromSecretStorage();
    await cr.checkKeyBackupAndEnable();
    await cr.restoreKeyBackup();
  } finally { recoveryKey = null; }
}

export { sdk };
