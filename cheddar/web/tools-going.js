"use strict";
{
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  const again = part("going", async () => {
    const { rows } = await call("/api/going");
    keyed($("going-list"), rows, (r) => r.id, (r) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      button("Delete", () => change("/api/going/remove", { id: r.id }), { "aria-label": `Delete: ${r.words}` })), (node, r) => {
      setText(node.querySelector("strong"), r.words);
      setText(node.querySelector(".hint"), `When you're going to ${r.place}${r.once ? ", next time only" : ""}`);
    });
    $("going-none").hidden = rows.length > 0;
  });
}
