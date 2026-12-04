/* POVU CONNECT service worker (M54.S01.T001): push only, no caching. The ERP push gateway sends a generic text (no sender or
 * message); a tap opens (or focuses) the app at the room. */
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));

self.addEventListener("push", (event) => {
  let d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = {}; }
  event.waitUntil(self.registration.showNotification(d.title || "POVU CONNECT", {
    body: d.body || "", tag: d.tag || "povu-connect", renotify: true,
    icon: "/povu-brand/connect/icons/app/connect-icon-192.png", badge: "/povu-brand/connect/icons/app/connect-icon-192.png",
    data: { url: typeof d.url === "string" && d.url.startsWith("/") ? d.url : "/" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const url = new URL(event.notification.data.url, self.location.origin);
  if (url.origin !== self.location.origin) return;
  event.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
    for (const w of wins) { if ("focus" in w) { w.navigate(url.href); return w.focus(); } }
    return self.clients.openWindow(url.href);
  }));
});
