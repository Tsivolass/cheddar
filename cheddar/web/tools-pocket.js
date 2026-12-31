"use strict";
{
  const again = part("pocket", async () => {
    const { phones, places } = await call("/api/places");
    const on = phones.filter((p) => p.gps);
    setText($("pocket-state"), on.length ? on.map((p) => `${p.name}: ${p.where || "not heard yet"}`).join(". ") : "GPS is off. Switch it on in the app, under Places.");
    keyed($("pocket-places"), places, (p) => p.id, (p) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      el("a", { target: "_blank", rel: "noreferrer", "aria-label": `${p.name} on the map` }, "Map"),
      button("Forget", () => confirmFirst(`Forget ${p.name}?`, "Its trips go too.", "Forget it", async () => { await call("/api/places/remove", { id: p.id }); again(); }),
        { "aria-label": `Forget ${p.name}` })), (node, p) => {
      setText(node.querySelector("strong"), p.name);
      setText(node.querySelector(".hint"), p.takes);
      node.querySelector("a").href = `https://www.google.com/maps/search/?api=1&query=${p.lat},${p.lon}`;
    });
  }, 30);
  $("place-form").onsubmit = (event) => {
    event.preventDefault();
    attempt(async () => {
      notice((await call("/api/places/link", { link: $("place-link").value, name: $("place-name").value })).text);
      $("place-form").reset();
      again();
    });
  };
}
