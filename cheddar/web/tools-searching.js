"use strict";
{
  const post = async (path, data) => { await attempt(() => call(path, data)); copies(); };
  const whenCopied = (at) => new Date(at * 1000).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });

  const picture = (id) => el("img", { src: `/files/picture?id=${id}`, alt: "", loading: "lazy", className: "finding-picture", onerror: (e) => e.target.remove() });

  const show = (rows) => keyed($("finding-list"), rows, (r) => r.id, (r) => {
    const open = (folder) => attempt(() => call("/api/files/open", { id: r.id, folder }));
    return el("li", {}, r.picture ? picture(r.id) : null, el("div", { title: r.path }, el("strong"), el("span", { className: "hint" }), el("span", { className: "hint" })),
      el("div", { className: "row" }, button("Open", () => open(false), { "aria-label": `Open ${r.name}` }), button("Show in folder", () => open(true), { "aria-label": `Show ${r.name} in its folder` })));
  }, (node, r) => {
    const [where, line] = node.querySelectorAll(".hint");
    setText(node.querySelector("strong"), r.name);
    setText(where, `In ${r.where}`);
    setText(line, r.line);
  });

  const reading = (s) => s.trouble || {
    downloading: `Downloading what I need, ${s.download}.`,
    reading: `Reading your files: ${s.done} of ${s.total}. I go slowly while you use the computer.`,
    resting: `Waiting until your game is over. ${s.count} files read so far.`,
    off: "Paused while ghost mode is on.",
  }[s.state] || `${count(s.count, "file")} read. What I keep about them takes ${Math.max(1, Math.round(s.bytes / 1e6))} MB.` + (s.full ? " That is as many as I take." : "");

  const files = part("finding", async () => {
    const s = await call("/api/files");
    $("finding-on").checked = s.on;
    $("finding-there").hidden = !s.on;
    setText($("finding-how"), s.on ? "Everything stays on this computer. Switching this off deletes what I read, not your files."
      : `Everything stays on this computer. When you switch it on I download ${s.download} once, then read Documents, Desktop, Downloads and Pictures while you are not busy.`);
    setText($("finding-state"), reading(s));
    show(s.results);
    const folders = [...s.folders.map((folder) => ({ folder, assets: false })), ...s.assets.map((folder) => ({ folder, assets: true }))];
    keyed($("finding-folders"), folders, (f) => `${f.assets} ${f.folder}`, (f) => el("li", {}, el("div", {}, el("strong", {}, f.folder), el("span", { className: "hint" }, f.assets ? "For game assets" : "")),
      el("div", { className: "row" }, button("Remove", async () => { await attempt(() => call("/api/files/folder", { ...f, remove: true })); files(); }, { "aria-label": `Stop reading ${f.folder}` }))));
  }, 10);

  $("finding-form").onsubmit = async (event) => {
    event.preventDefault();
    let found;
    if (!await attempt(async () => { found = await call("/api/files/find", { words: $("finding-words").value, kind: $("finding-kind").value }); })) return;
    show(found.results);
    $("finding-none").hidden = found.sure;
    setText($("finding-none"), found.results.length ? "I'm not sure about these, but they come closest." : "I can't find it.");
  };
  $("finding-add").onsubmit = async (event) => {
    event.preventDefault();
    if (await attempt(() => call("/api/files/folder", { folder: $("finding-folder").value, assets: $("finding-assets").checked }))) $("finding-add").reset();
    files();
  };
  $("finding-on").onchange = () => {
    const on = $("finding-on").checked;
    const send = async () => { await attempt(() => call("/api/files/switch", { on })); files(); };
    if (on) return send();
    $("finding-on").checked = true;
    confirmFirst("Stop reading your files?", "What I read from them is deleted. The files stay as they are.", "Stop and delete", send);
  };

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
