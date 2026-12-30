"use strict";
{
  const size = (bytes) => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.ceil(bytes / 1e3)} KB`;
  const send = async (path, data) => { const done = await attempt(async () => { await call(path, data); return true; }); versions(); return done; };
  let open = null;        // the file whose versions are shown

  const state = (s) => s.trouble || {
    off: s.on ? "Paused while ghost mode is on." : "Off. Nothing new is copied.",
    resting: "Waiting until your game is over.",
    copying: `Copying your files: ${s.done} of ${s.total}.`,
  }[s.state] || `${count(s.count, "file")} followed. The copies use ${size(s.bytes)}.${s.full ? " That is all the room you gave me." : ""}`;

  const difference = async (id) => {
    let found;
    if (!await attempt(async () => { found = await call(`/api/undo/diff?id=${id}`); return true; })) return;
    $("undo-diff").hidden = false;
    if (!found.lines) return $("undo-diff").replaceChildren("I can only compare text files.");
    if (!found.lines.length) return $("undo-diff").replaceChildren("It is the same as now.");
    $("undo-diff").replaceChildren(...found.lines.map((line) => el("span", { className: { "+": "add", "-": "gone" }[line[0]] ?? "" }, line || " ")));
  };

  const show = async () => {
    $("undo-file").hidden = !open;
    if (!open) return;
    const { name, rows } = await call(`/api/undo/versions?id=${open}`);
    setText($("undo-name"), `Versions of ${name}`);
    keyed($("undo-versions"), rows, (v) => v.id, (v) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      el("div", { className: "row" },
        button("Compare with now", () => difference(v.id), { "aria-label": `Compare the version from ${v.when}` }),
        button("Open a copy", () => send("/api/undo/open", { id: v.id }), { "aria-label": `Open a copy from ${v.when}` }),
        button("Bring back", () => confirmFirst(`Bring back ${name} from ${v.when}?`, "The one now is kept.", "Bring back", async () => {
          if (await send("/api/undo/restore", { id: v.id })) notice("Done.");
        }), { "aria-label": `Bring back the version from ${v.when}` }))), (node, v) => {
      setText(node.querySelector("strong"), v.when);
      setText(node.querySelector(".hint"), [size(v.size), v.current ? "as it is now" : ""].filter(Boolean).join(", "));
    });
  };

  const versions = part("file-history", async () => {
    const words = $("undo-words").value.trim();
    const s = await call(`/api/undo?words=${encodeURIComponent(words)}${$("undo-all").checked ? "&all=1" : ""}`);
    $("undo-on").checked = s.on;
    setText($("undo-state"), state(s));
    if (document.activeElement !== $("undo-limit")) $("undo-limit").value = s.limit;
    keyed($("undo-folders"), s.folders, (f) => f, (f) => el("li", {}, el("div", {}, el("strong", {}, f)),
      el("div", { className: "row" }, button("Remove", () => confirmFirst("Stop following this folder?", "The old versions of its files are deleted. The files stay.", "Remove",
        () => send("/api/undo/folder", { folder: f, remove: true })), { "aria-label": `Remove ${f}` }))));
    keyed($("undo-list"), s.rows, (r) => r.id, (r) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      el("div", { className: "row" }, button("Versions", () => { open = r.id; $("undo-diff").hidden = true; versions(); }, { "aria-label": `Versions of ${r.name}` }))), (node, r) => {
      node.querySelector("div").title = r.path;
      setText(node.querySelector("strong"), r.name);
      setText(node.querySelector(".hint"), [`In ${r.where}`, r.line].filter(Boolean).join(", "));
    });
    $("undo-none").hidden = !!s.rows.length;
    setText($("undo-none"), words ? "I follow no file like that." : "No changes.");
    await show().catch(() => { open = null; $("undo-file").hidden = true; });
  }, 15);

  $("undo-on").onchange = () => send("/api/undo/switch", { on: $("undo-on").checked });
  $("undo-add").onsubmit = async (event) => {
    event.preventDefault();
    if (await send("/api/undo/folder", { folder: $("undo-folder").value })) $("undo-add").reset();
  };
  $("undo-limit").onchange = () => send("/api/undo/limit", { gb: Number($("undo-limit").value) });
  $("undo-clear").onclick = () => confirmFirst("Delete every old version?", "Your files stay as they are.", "Delete", () => send("/api/undo/clear", {}));
  $("undo-search").onsubmit = (event) => { event.preventDefault(); versions(); };
  $("undo-words").oninput = versions;
  $("undo-all").onchange = versions;

  // -- photos --

  const changed = new Map();      // id -> what the user ticked or unticked themselves, for the list `list`
  let list = 0, rows = new Map();
  const ticked = () => [...rows.values()].filter((p) => changed.get(p.id) ?? p.tick);
  const counted = () => {
    const chosen = ticked();
    $("photo-delete").disabled = !chosen.length;
    setText($("photo-count"), chosen.length ? `${count(chosen.length, "photo")}, ${size(chosen.reduce((sum, p) => sum + p.bytes, 0))}` : "Nothing is ticked.");
  };
  const TITLES = { same: "The same picture", blurry: "Blurry", dark: "Very dark", empty: "Almost empty", screenshots: "Old screenshots" };

  const card = (p) => {
    const box = el("input", { type: "checkbox", onchange: (e) => { changed.set(p.id, e.target.checked); counted(); } });
    return el("li", {}, el("label", {}, el("img", { src: `/photos/small?id=${p.id}&list=${list}`, alt: p.name, loading: "lazy" }),
      el("span", { className: "switch" }, box, el("span", {}, p.name)), el("span", { className: "hint" })));
  };
  const group = (g) => el("div", {}, el("h3"), el("ul", { className: "photos" }));

  const photos = part("photo-sort", async () => {
    const s = await call("/api/photos");
    if (s.number !== list) { list = s.number; changed.clear(); $("photo-groups").replaceChildren(); }
    $("photo-stop").hidden = !s.busy;
    setText($("photo-state"), [s.words, s.away ? `${s.away} are only online, so I left them.` : "", s.full ? "There are too many, so I looked at part of them." : "",
      s.more ? `${s.more} more will show when you have dealt with these.` : ""].filter(Boolean).join(" "));
    rows = new Map(s.groups.flatMap((g) => g.photos).map((p) => [p.id, p]));
    keyed($("photo-groups"), s.groups, (g) => `${g.kind} ${g.photos[0].id}`, group, (node, g) => {
      setText(node.querySelector("h3"), g.kind === "same" && g.why ? `${TITLES.same}. I'd keep the first one: ${g.why}.` : `${TITLES[g.kind]}: ${g.total}`);
      keyed(node.querySelector("ul"), g.photos, (p) => p.id, card, (li, p) => {
        li.querySelector("input").checked = changed.get(p.id) ?? p.tick;
        setText(li.querySelector(".hint"), [p.size, size(p.bytes), p.when, p.where, p.extras.length ? `with ${p.extras.join(", ")}` : ""].filter(Boolean).join(", "));
      });
    });
    $("photo-actions").hidden = !rows.size;
    counted();
    if (s.busy) setTimeout(photos, 1500);
  });

  $("photo-form").onsubmit = async (event) => {
    event.preventDefault();
    await attempt(() => call("/api/photos/scan", { folder: $("photo-folder").value }));
    photos();
  };
  $("photo-stop").onclick = async () => { await attempt(() => call("/api/photos/stop", {})); photos(); };
  $("photo-delete").onclick = () => {
    const chosen = ticked(), number = list;
    confirmFirst(`Remove ${count(chosen.length, "photo")}?`, `${size(chosen.reduce((sum, p) => sum + p.bytes, 0))}. You can get them back from the recycle bin or the "Cheddar removed" folder.`, "Remove", async () => {
      await attempt(async () => notice((await call("/api/photos/delete", { number, ids: chosen.map((p) => p.id) })).words));
      photos();
    });
  };
}
