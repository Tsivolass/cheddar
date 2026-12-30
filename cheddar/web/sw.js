"use strict";
// Shows Cheddar's messages on a phone or computer that asked for them, also while the page is closed.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("push", (event) => {
  let said = {};
  try {
    said = event.data.json();
  } catch { /* the words below will do */ }
  const page = typeof said.page === "string" && /^\/[a-z]/.test(said.page) ? said.page : "/";
  event.waitUntil(self.registration.showNotification("Cheddar", { body: said.text || "Something happened. Open me to see what.", icon: "/icon-192.png", badge: "/icon-192.png", data: { page } }));
});
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const page = event.notification.data?.page || "/";
  event.waitUntil(self.clients.matchAll({ type: "window" }).then((pages) => (pages.length && page === "/" ? pages[0].focus() : self.clients.openWindow(page))));
});
// The copy of the trips (see tools-living.js) opens without a connection too.
self.addEventListener("fetch", (event) => {
  const path = new URL(event.request.url).pathname;
  if (path === "/trip.html" || path === "/style.css") event.respondWith(fetch(event.request).catch(async () => (await caches.match(path)) || Response.error()));
});
