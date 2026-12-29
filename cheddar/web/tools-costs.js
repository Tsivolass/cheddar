"use strict";
{
  let editing = null;     // {id} of the row that is changed in the form, or {paper, last} of a receipt that it was filled from

  const fill = (r, from) => {
    editing = from;
    $("paying-name").value = r.name;
    $("paying-price").value = r.price;
    $("paying-every").value = r.every;
    $("paying-kind").value = r.kind || "subscription";
    $("paying-trial").value = r.over ? "" : r.trial;
    setText($("paying-edit"), from && from.id ? `Change ${r.name}` : "Add one");
    $("paying-drop").hidden = !from;
    $("paying-form").scrollIntoView({ block: "center" });
    $(r.name ? "paying-price" : "paying-name").focus();
  };
  const clear = () => { editing = null; $("paying-form").reset(); $("paying-every").value = "month"; setText($("paying-edit"), "Add one"); $("paying-drop").hidden = true; };
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), el("div", { className: "row" }, ...buttons));

  const again = part("paying", async () => {
    const { rows, subscriptions, bills, year, hints, every } = await call("/api/paying");
    if (!$("paying-every").length) { $("paying-every").append(...every.map((e) => el("option", { value: e }, e))); $("paying-every").value = "month"; }
    setText($("paying-total"), year && `${sentence([subscriptions && `${subscriptions} a month for subscriptions`, bills && `about ${bills} a month for bills`].filter(Boolean).join(" and "))}. That's ${year} a year.`);
    keyed($("paying-list"), rows, (r) => r.id, (r) => {
      const node = line(button("Change", () => fill(node.item, { id: r.id }), { "aria-label": `Change ${r.name}` }), button("Cancelled", () => change("/api/paying/stopped", { id: r.id }), { "aria-label": `I cancelled ${r.name}` }),
        button("Delete", () => change("/api/paying/remove", { id: r.id }), { className: "danger", "aria-label": `Delete ${r.name}` }));
      return node;
    }, (node, r) => {
      node.item = r;
      setText(node.querySelector("strong"), r.name + (r.costs ? `, ${r.costs}` : ""));
      setText(node.querySelector(".hint"), [r.over ? "The trial has ended. If you pay for it now, press Change" : r.words, r.was && `It was ${r.was} before`, r.sure ? "" : "I saw it only once"].filter(Boolean).join(". ").replace(/\.*$/, "."));
      node.querySelector(".hint").hidden = !(r.words || r.was || !r.sure);
      node.classList.toggle("good", !!r.trial && !r.over);
    });
    $("paying-hints").hidden = !hints.length;
    keyed($("paying-hints").querySelector("ul"), hints, (h) => h.paper, (h) => line(button("Add", () => fill(h, { paper: h.paper, last: h.last })), button("No", () => change("/api/paying/no", { paper: h.paper }))), (node, h) => {
      setText(node.querySelector("strong"), h.name);
      setText(node.querySelector(".hint"), [h.price && `${h.price} euros`, h.trial && `trial until ${h.trial}`].filter(Boolean).join(", "));
    });
  }, 30);

  $("paying-form").onsubmit = async (event) => {
    event.preventDefault();
    const data = { ...editing, name: $("paying-name").value, price: $("paying-price").value, every: $("paying-every").value, kind: $("paying-kind").value, trial: $("paying-trial").value };
    if (await attempt(() => call("/api/paying", data))) { clear(); notice("Saved."); }
    again();
  };
  $("paying-drop").onclick = clear;
  $("paying-read").onclick = async () => {
    let found;
    if (!await attempt(async () => { found = await call("/api/paying/words", { words: $("paying-mail").value }); })) return;
    if (!found.name && !found.price && !found.trial) return notice("I find no name, price or date in it.");
    fill(found, null);
    $("paying-mail").value = "";
    notice("Check it, then press Save.");
  };
  $("paying-go").onclick = () => $("paying-file").click();
  $("paying-file").onchange = async () => {
    const file = $("paying-file").files[0];
    if (!file) return;
    $("paying-file").value = "";
    setText($("paying-result"), "Reading it");
    try {
      if (file.size > 12 << 20) throw new Error("That file is too large.");
      const bytes = new Uint8Array(await file.arrayBuffer());
      let text = "";
      for (let i = 0; i < bytes.length; i += 32768) text += String.fromCharCode(...bytes.subarray(i, i + 32768));
      setText($("paying-result"), (await call("/api/paying/file", { file: btoa(text) })).words);
    } catch (error) {
      setText($("paying-result"), error.message);
    }
    again();
  };
}
