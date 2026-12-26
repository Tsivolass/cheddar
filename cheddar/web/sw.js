"use strict";
// Shows Cheddar's messages on a phone or computer that asked for them, also while the page is closed.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("push", (event) => {
  let text = "Something happened. Open me to see what.";
  try {
    text = event.data.json().text || text;
  } catch { /* the words above will do */ }
  event.waitUntil(self.registration.showNotification("Cheddar", { body: text, icon: "/icon-192.png", badge: "/icon-192.png" }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: "window" }).then((pages) => (pages.length ? pages[0].focus() : self.clients.openWindow("/"))));
});
