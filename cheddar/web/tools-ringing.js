"use strict";
{
  const KINDS = { android: "Android app", iphone: "iPhone app", browser: "in a browser" };
  const again = part("myphone", async () => {
    const { phones, friends, guard, pair } = await call("/api/ringing");
    $("ring-friends").checked = friends;
    $("ring-guard").checked = guard;
    $("no-handsets").hidden = phones.length > 0;
    $("phone-first").hidden = Boolean(pair);
    keyed($("handsets"), phones, (p) => p.id, (p) => el("li", {}, el("div", { className: "row" }, el("strong"), el("span", { className: "hint" }),
      button("Let it ring", () => attempt(() => call("/api/ringing/test", { id: p.id }))),
      button("Rename", async () => { if (await ask(p)) again(); }),
      button("Remove", async () => { if (await confirmFirst(`Remove ${p.name}?`, "It can't ring or call any more until it is connected again.", "Remove", () => call("/api/ringing/remove", { id: p.id }))) again(); }, { className: "danger" }))),
    (node, p) => {
      setText(node.querySelector("strong"), p.name);
      setText(node.querySelector(".hint"), `${KINDS[p.app]}, ${p.here ? "connected" : "not connected"}`);
      node.querySelector("button").disabled = !p.here;
    });
  }, 4);
  const ask = (p) => {
    const name = el("input", { value: p.name, maxLength: 30, required: true, autocomplete: "off", "aria-label": "Name" });
    return openDialog({ title: "Rename the phone", body: [el("p", {}, 'With a name like "Maria\'s phone", you can say "call Maria\'s phone".'), name], submit: "Rename",
      run: () => call("/api/ringing/rename", { id: p.id, name: name.value }) });
  };
  const choose = (data) => attempt(() => call("/api/ringing/choose", data)).then(again);
  $("iphone-how").href = "https://github.com/Tsivolass/cheddar/blob/main/docs/phone.md";
  $("ring-friends").onchange = () => choose({ friends: $("ring-friends").checked });
  $("ring-guard").onchange = () => choose({ guard: $("ring-guard").checked });
}
