"use strict";
{
  const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), ...buttons);
  const name = (node, title, words) => { setText(node.querySelector("strong"), title); setText(node.querySelector(".hint"), words); };
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  const visit = (what) => el("a", { className: "visit", target: "_blank", rel: "noreferrer", hidden: true }, what);
  const link = (node, to) => { const a = node.querySelector(".visit"); a.hidden = !to; if (to) a.href = to; };

  const again = part("prices", async () => {
    const { claude, couriers, prices, parcels } = await call("/api/errands");
    setText($("price-how"), claude
      ? "I read the shops' pages a few times a day, for free. Claude finds the pages, and looks again every few days if a shop doesn't let me read its page. Each time costs a cent or two."
      : "Without a Claude key I need the link to the shop's page.");
    keyed($("price-list"), prices, (p) => p.id, (p) => line(visit("Open"), button("Stop", () => change("/api/price/remove", { id: p.id }), { "aria-label": `Stop watching ${p.thing}` })), (node, p) => {
      name(node, sentence(p.thing), [p.price ? `${sentence(p.price)} at ${p.shop}` : "", `You want it under ${p.under}`, p.trouble || (p.price ? "" : "I'm looking")].filter(Boolean).join(". ").replace(/\.?$/, "."));
      node.classList.toggle("good", p.low);
      link(node, p.link);
    });
    if ($("parcel-courier").length === 1) $("parcel-courier").append(...couriers.map((c) => el("option", { value: c.key }, c.name)));
    keyed($("parcel-list"), parcels, (p) => p.id, (p) => line(visit("Open"), button("It's here", () => change("/api/parcel/arrived", { id: p.id }), { "aria-label": `${p.name || p.number} is here` }),
      button("Delete", () => change("/api/parcel/remove", { id: p.id }), { className: "danger", "aria-label": `Delete ${p.name || p.number}` })), (node, p) => {
      name(node, p.words, [p.courier, p.number, p.line, p.looked && `looked ${p.looked}`].filter(Boolean).join(", "));
      node.querySelector("button").hidden = p.stage === "delivered" || p.stage === "back";
      link(node, p.link);
    });
    $("parcels").hidden = false;
  }, 20);

  const send = (form, path, data, words) => {
    $(form).onsubmit = async (event) => {
      event.preventDefault();
      if (await attempt(async () => { await call(path, data()); return true; })) { $(form).reset(); notice(words); }
      again();
    };
  };
  send("price-form", "/api/price", () => ({ thing: $("price-thing").value, under: $("price-under").value, link: $("price-link").value }), "I'm watching it.");
  send("parcel-form", "/api/parcel", () => ({ number: $("parcel-number").value, name: $("parcel-name").value, courier: $("parcel-courier").value }), "I'm following it.");
}
