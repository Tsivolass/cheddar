"use strict";
{
  /** Sends something and shows the part again. Returns whether it went well. */
  const send = async (again, path, data, words) => {
    const done = await attempt(async () => (await call(path, data)) ?? {});
    if (done && (words || done.text)) notice(words || done.text);
    again();
    return Boolean(done);
  };
  const options = (select, rows) => {
    const now = JSON.stringify(rows), before = select.value;
    if (select.shown === now) return;
    select.shown = now;
    select.replaceChildren(...rows.map((r) => el("option", { value: r.id }, r.name)));
    if (rows.some((r) => String(r.id) === before)) select.value = before;
  };
  /** Only draws an item again when something about it is different, so that nothing loses focus. */
  const changed = (node, item) => {
    const now = JSON.stringify(item);
    if (node.shown === now) return false;
    node.shown = now;
    return true;
  };
  const fill = (input, value) => { if (document.activeElement !== input) input.value = value; };

  // ---- the trailer ----
  let moments = [];
  const order = (rows) => send(trailer, "/api/trailer/arrange", { order: rows.map((m) => [m.id, m.on]) });
  const move = (id, by) => {
    const rows = [...moments], from = rows.findIndex((m) => m.id === id), to = from + by;
    if (from < 0 || to < 0 || to >= rows.length) return;
    rows.splice(to, 0, ...rows.splice(from, 1));
    order(rows);
  };
  const trailer = part("trailer", async () => {
    const now = await call("/api/trailer");
    moments = now.moments;
    fill($("trailer-length"), now.length);
    fill($("trailer-fps"), now.fps);
    fill($("trailer-title"), now.title);
    fill($("trailer-music"), now.music);
    const busy = now.progress !== null;
    setText($("trailer-state"), !now.possible ? "Making trailers works on Windows." : busy ? `${now.doing || "Working on it."} ${now.progress} percent.`
      : now.trouble || (now.made ? `Ready: ${now.made}, next to your clips.` : `${count(now.clips, "video")} to choose from.`));
    $("trailer-stop").hidden = !busy;
    $("trailer-show").hidden = !now.made;
    $("trailer-make").disabled = $("trailer-find").disabled = busy || !now.possible;
    keyed($("trailer-files"), now.files, (f) => f, (f) => el("li", {}, el("div", {}, el("span", { className: "hint" }, f)),
      button("Remove", () => send(trailer, "/api/trailer/file/remove", { path: f }), { "aria-label": `Remove ${f}` })));
    keyed($("trailer-moments"), moments, (m) => `${m.id} ${m.name} ${m.at}`, (m) => {
      const tick = el("input", { type: "checkbox", "aria-label": `Use the moment at ${m.at} of ${m.name}` });
      tick.onchange = () => order(moments.map((row) => (row.id === m.id ? { ...row, on: tick.checked } : row)));
      return el("li", {}, tick, m.still ? el("img", { src: `/trailer-still.jpg?id=${m.id}&at=${m.at}`, alt: "", className: "finding-picture" }) : null,
        el("div", {}, el("span", { className: "hint" }, `${m.at} in ${m.name}`)),
        button("Up", () => move(m.id, -1), { "aria-label": `Move the moment at ${m.at} of ${m.name} up` }),
        button("Down", () => move(m.id, 1), { "aria-label": `Move the moment at ${m.at} of ${m.name} down` }));
    }, (node, m) => { node.querySelector("input").checked = m.on; });
  }, 3);
  const settings = () => ({ length: Number($("trailer-length").value) || 45, fps: Number($("trailer-fps").value), title: $("trailer-title").value, music: $("trailer-music").value });
  $("trailer-form").onchange = () => send(trailer, "/api/trailer/set", settings());      // or the next look would undo what was typed
  const work = async (path) => { if (await send(trailer, "/api/trailer/set", settings())) send(trailer, path, {}); };
  $("trailer-form").onsubmit = (event) => { event.preventDefault(); work("/api/trailer/make"); };
  $("trailer-find").onclick = () => work("/api/trailer/find");
  $("trailer-stop").onclick = () => send(trailer, "/api/trailer/stop", {}, "Stopped.");
  $("trailer-show").onclick = () => send(trailer, "/api/trailer/show", {});
  $("trailer-add").onsubmit = async (event) => {
    event.preventDefault();
    if (await send(trailer, "/api/trailer/file", { path: $("trailer-path").value }, "Added.")) $("trailer-add").reset();
  };

  // ---- coaching ----
  const watch = (id, seconds) => attempt(async () => {
    const response = await fetch(`/clip.mp4?id=${id}`), film = await response.blob();
    if (!response.ok || !film.size) throw new Error("That video isn't there any more.");
    const address = URL.createObjectURL(film);
    const video = el("video", { src: address, controls: true, playsInline: true, className: "large" });
    video.onloadedmetadata = () => { video.currentTime = Math.max(0, seconds - 2); video.play().catch(() => {}); };
    openDialog({ title: "Your clip", wide: true, submit: null, cancel: "Close", body: [video] }).then(() => { video.pause(); URL.revokeObjectURL(address); });
  });
  const coach = part("coach", async () => {
    const now = await call("/api/coach");
    options($("coach-clip"), now.clips);
    $("coach-go").disabled = now.busy || !now.clips.length || !now.claude;
    setText($("coach-state"), !now.claude ? "Coaching needs a Claude key. It goes on the Settings page." : now.busy ? "Watching the clip." : now.trouble || (now.clips.length ? "" : "No clips yet."));
    setText($("coach-habit"), now.habit);
    $("coach-forget").hidden = !now.reviews.length;
    keyed($("coach-list"), now.reviews.map((r, n) => ({ ...r, n })), (r) => r.n, () => el("div", { className: "outcome" }), (node, r) => {
      if (!changed(node, r)) return;
      node.replaceChildren(el("h3", {}, `${r.game}, ${r.when}`), el("ul", { className: "lines" }, ...r.mistakes.map((m) => el("li", {},
        m.picture ? el("img", { src: picturePath(m.picture), alt: "", className: "finding-picture" }) : null,
        el("div", {}, el("strong", {}, `At ${m.at}: ${m.what}`), el("span", { className: "hint" }, m.instead)),
        button("Watch", () => watch(m.clip, m.seconds), { "aria-label": `Watch the clip at ${m.at}` })))));
    });
  }, 4);
  $("coach-form").onsubmit = (event) => { event.preventDefault(); send(coach, "/api/coach/look", { id: Number($("coach-clip").value) }); };
  $("coach-forget").onclick = () => confirmFirst("Delete all advice?", "The pictures with it are deleted too.", "Delete", () => send(coach, "/api/coach/forget", {}));

  // ---- where was I ----
  const where = part("wherewas", async () => {
    const now = await call("/api/wherewas");
    $("where-on").checked = now.on;
    setText($("where-state"), now.trouble);
    keyed($("where-list"), now.games, (g) => g.key, () => el("div", { className: "outcome" }), (node, g) => {
      if (!changed(node, g)) return;
      node.replaceChildren(el("h3", {}, g.name), ...g.notes.map((words) => el("p", {}, words)),
        el("div", { className: "row" }, ...g.pictures.map((p) => el("img", { src: picturePath(p), alt: `A picture of ${g.name}`, className: "finding-picture", onclick: () => viewPicture(picturePath(p), g.name) }))),
        el("div", { className: "row" }, button("Delete", () => confirmFirst(`Delete what I keep about ${g.name}?`, "The pictures and notes are deleted.", "Delete",
          () => send(where, "/api/wherewas/remove", { key: g.key })), { className: "danger", "aria-label": `Delete what I keep about ${g.name}` })));
    });
  }, 30);
  $("where-on").onchange = () => send(where, "/api/wherewas/on", { on: $("where-on").checked });
  $("where-form").onsubmit = async (event) => {
    event.preventDefault();
    if (await send(where, "/api/wherewas/note", { game: $("where-game").value, words: $("where-words").value }, "Noted.")) $("where-form").reset();
  };

  // ---- saves ----
  const saves = part("saves", async () => {
    const now = await call("/api/saves");
    $("saves-all").checked = now.all;
    setText($("saves-where"), `The copies are zip files in ${now.where}. I keep the last 10 and one for each of the last 4 weeks.`);
    $("saves-none").hidden = Boolean(now.games.length);
    keyed($("saves-list"), now.games, (g) => g.key, () => el("div", { className: "outcome" }), (node, g) => {
      if (!changed(node, g)) return;
      const on = el("input", { type: "checkbox", checked: g.on });
      on.onchange = () => send(saves, "/api/saves/on", { key: g.key, on: on.checked });
      const which = el("select", { "aria-label": `Copy of ${g.name}` }, ...g.copies.map((c) => el("option", { value: c.file }, sentence(c.when))));
      const bring = button("Bring back", () => confirmFirst(`Bring back the save of ${g.name}?`, `The one from ${which.selectedOptions[0].textContent.toLowerCase()} replaces the one you have now, which is kept as a copy.`,
        "Bring back", () => send(saves, "/api/saves/restore", { key: g.key, file: which.value })));
      node.replaceChildren(el("h3", {}, g.name), el("p", { className: "hint" }, g.folder || "I don't know where its saves are now."),
        el("p", {}, g.trouble), el("label", { className: "switch" }, on, el("span", {}, `Copy the saves of ${g.name} by myself`)),
        el("div", { className: "row" }, button("Copy now", () => send(saves, "/api/saves/copy", { key: g.key }), { "aria-label": `Copy the saves of ${g.name} now` }),
          g.trouble.includes("500 MB") ? button("Copy anyway", () => send(saves, "/api/saves/copy", { key: g.key, big: true })) : null,
          ...(g.copies.length ? [which, bring] : [])));
    });
  }, 30);
  $("saves-all").onchange = () => send(saves, "/api/saves/on", { on: $("saves-all").checked });
  $("saves-form").onsubmit = async (event) => {
    event.preventDefault();
    if (await send(saves, "/api/saves/folder", { name: $("saves-name").value, folder: $("saves-folder").value }, "Saved.")) $("saves-form").reset();
  };
}
