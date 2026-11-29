// PWA install flow (M52 G12). No imports, so node can unit-test it (tests/unit/pwa-install.test.mjs).
// Chromium/Android fires `beforeinstallprompt`: we keep the event and show our own "Install" button. iOS Safari has no such
// event: there the only way is Share -> "Add to Home Screen", so we show that instruction instead of a button.

export type InstallState = "installed" | "promptable" | "ios_manual" | "unavailable";
interface PromptEvent { preventDefault(): void; prompt(): Promise<void> | void; userChoice?: Promise<{ outcome: "accepted" | "dismissed" }> }
interface Env { standalone: boolean; userAgent: string; maxTouchPoints: number }

const DISMISS_KEY = "povu-install-dismissed-at";
const DISMISS_DAYS = 14;   // "Not now" hides the hint for two weeks, not for ever

let deferred: PromptEvent | null = null;
let installed = false;

export function isIos(env: Pick<Env, "userAgent" | "maxTouchPoints">): boolean {
  return /iPhone|iPad|iPod/.test(env.userAgent) || (/Macintosh/.test(env.userAgent) && env.maxTouchPoints > 1);   // iPadOS reports a Mac
}

export function installState(env: Env): InstallState {
  if (installed || env.standalone) return "installed";
  if (deferred) return "promptable";
  // only Safari can add to the home screen on iOS; in-app browsers and other iOS browsers cannot
  if (isIos(env) && /Safari/.test(env.userAgent) && !/CriOS|FxiOS|EdgiOS/.test(env.userAgent)) return "ios_manual";
  return "unavailable";
}

/** Start listening on `target` (window). Returns a function that stops listening. */
export function watchInstall(target: { addEventListener: (t: string, f: (e: unknown) => void) => void; removeEventListener: (t: string, f: (e: unknown) => void) => void },
                             onChange: () => void): () => void {
  const onPrompt = (e: unknown) => { (e as PromptEvent).preventDefault(); deferred = e as PromptEvent; onChange(); };   // no browser mini-infobar
  const onInstalled = () => { deferred = null; installed = true; onChange(); };
  target.addEventListener("beforeinstallprompt", onPrompt);
  target.addEventListener("appinstalled", onInstalled);
  return () => { target.removeEventListener("beforeinstallprompt", onPrompt); target.removeEventListener("appinstalled", onInstalled); };
}

/** Show the browser's install dialog. The event can be used once, so it is dropped whatever the user answers. */
export async function promptInstall(): Promise<"accepted" | "dismissed" | "unavailable"> {
  const ev = deferred;
  if (!ev) return "unavailable";
  deferred = null;
  await ev.prompt();
  const choice = ev.userChoice ? await ev.userChoice : { outcome: "dismissed" as const };
  if (choice.outcome === "accepted") installed = true;
  return choice.outcome;
}

export function dismissed(store: { getItem(k: string): string | null }, now: number = Date.now()): boolean {
  try { const at = Number(store.getItem(DISMISS_KEY)); return at > 0 && now - at < DISMISS_DAYS * 86_400_000; } catch { return false; }
}

export function dismiss(store: { setItem(k: string, v: string): void }, now: number = Date.now()): void {
  try { store.setItem(DISMISS_KEY, String(now)); } catch { /* storage blocked: the hint simply shows again next time */ }
}

export function _resetForTests(): void { deferred = null; installed = false; }
