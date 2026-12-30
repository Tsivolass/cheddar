"use strict";
{
  part("pocket", async () => {
    const { phones, places } = await call("/api/places");
    const on = phones.filter((p) => p.gps);
    setText($("pocket-state"), on.length ? on.map((p) => `${p.name}: ${p.where || "not heard yet"}`).join(". ") : "GPS is off. Switch it on in the app, under Places.");
    keyed($("pocket-places"), places, (p) => p.id, () => el("li"), (node, p) => setText(node, p.takes ? `${p.name}: ${p.takes.toLowerCase()}` : p.name));
  }, 30);
}
