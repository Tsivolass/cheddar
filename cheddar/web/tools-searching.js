"use strict";
{
  const post = async (path, data) => { await attempt(() => call(path, data)); copies(); };
  const whenCopied = (at) => new Date(at * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });

  const copies = part("copied", async () => {
    const about = $("copied-about").value.trim();
    const { on, works, rows } = await call(`/api/copied?about=${encodeURIComponent(about)}`);
    $("copied-on").checked = on;
    $("copied-on").disabled = !works && !on;
    $("copied-kept").hidden = !on;
    if (!works) setText($("copied-how"), "This works on Windows only.");
    keyed($("copied-list"), rows, (r) => r.id, (r) => {
      const node = el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), el("div", { className: "row" },
        button("Copy", async () => { if (await attempt(() => call("/api/copied/copy", { id: r.id }))) notice("Copied. Paste it where you want it."); }),
        button("Delete", () => post("/api/copied/remove", { id: r.id }), { className: "danger" })));
      return node;
    }, (node, r) => {
      setText(node.querySelector("strong"), r.words);
      setText(node.querySelector(".hint"), [whenCopied(r.at), r.program].filter(Boolean).join(", "));
    });
    $("copied-none").hidden = !!rows.length;
    setText($("copied-none"), about ? "Nothing like that." : "Nothing yet.");
  }, 10);

  $("copied-on").onchange = () => {
    const on = $("copied-on").checked;
    if (on) return post("/api/copied/switch", { on });
    $("copied-on").checked = true;
    confirmFirst("Stop keeping what you copy?", "What I have so far is deleted.", "Stop and delete", async () => post("/api/copied/switch", { on }));
  };
  $("copied-form").onsubmit = (event) => { event.preventDefault(); copies(); };
  $("copied-about").oninput = copies;
  $("copied-clear").onclick = () => confirmFirst("Delete all of it?", "Everything you copied that I kept.", "Delete all", async () => post("/api/copied/remove", {}));
}
