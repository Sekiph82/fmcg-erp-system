"use client";

import { useEffect, useState } from "react";
import { tx } from "@/lib/i18n/core";
import { dismiss, dismissed, installState, promptInstall, watchInstall, type InstallState } from "@/lib/pwa_install";

const env = () => ({ standalone: window.matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true,
  userAgent: navigator.userAgent, maxTouchPoints: navigator.maxTouchPoints });

/** "Install the app" bar (M52 G12): a real install button where the browser supports it, the Add-to-Home-Screen steps on iOS Safari. */
export function PwaInstallPrompt() {
  const [state, setState] = useState<InstallState>("unavailable");
  const [hidden, setHidden] = useState(true);

  useEffect(() => {
    const refresh = () => setState(installState(env()));
    setHidden(dismissed(localStorage));
    refresh();
    return watchInstall(window, refresh);
  }, []);

  if (hidden || (state !== "promptable" && state !== "ios_manual")) return null;
  const later = () => { dismiss(localStorage); setHidden(true); };
  return (
    <div role="region" aria-label={tx("Install the POVU app")} data-testid="pwa-install"
      className="fixed inset-x-2 bottom-2 z-50 mx-auto max-w-md rounded-lg border border-indigo-200 bg-white p-3 text-sm text-gray-900 shadow-lg">
      <p className="font-semibold">{tx("Install the POVU app")}</p>
      {state === "promptable"
        ? <p className="text-gray-700">{tx("Open POVU from your home screen, full screen, like any other app.")}</p>
        : <p className="text-gray-700" data-testid="pwa-install-ios">{tx("In Safari, tap the Share button, then \"Add to Home Screen\".")}</p>}
      <div className="mt-2 flex justify-end gap-2">
        <button type="button" className="rounded border px-3 py-1" onClick={later}>{tx("Not now")}</button>
        {state === "promptable" && <button type="button" data-testid="pwa-install-button" className="rounded bg-indigo-600 px-3 py-1 text-white"
          onClick={() => promptInstall().then((o) => { if (o !== "accepted") later(); setState(installState(env())); })}>{tx("Install")}</button>}
      </div>
    </div>
  );
}
