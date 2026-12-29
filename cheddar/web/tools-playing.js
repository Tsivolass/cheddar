"use strict";
{
  const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), buttons.length ? el("div", { className: "row" }, ...buttons) : null);
  const name = (node, title, words) => { setText(node.querySelector("strong"), title); setText(node.querySelector(".hint"), words); };
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  let state = null;
  const options = (list, items) => keyed(list, items, (i) => i.value, (i) => el("option", { value: i.value }), (node, i) => setText(node, i.text));

  const again = part("hints", async () => {
    state = await call("/api/games");
    const { hints, games, night, build, desks } = state;
    $("hints-on").checked = hints.on;
    $("hints-on").disabled = !hints.ready;
    setText($("hints-how"), hints.ready ? `Each hint costs about a cent. Today I gave ${count(hints.today, "hint")}, and I stop at ${hints.most}.` : "I need a Claude key for that, and to be allowed to send pictures. Both are in Settings.");

    setText($("games-left"), games.left === null ? "" : games.left > 0 ? `${count(games.left, "game")} left.` : "That was the last one.");
    $("games-stop").hidden = games.left === null;
    keyed($("games-taught"), games.taught, (g) => g.game, (g) => line(button("Forget", () => change("/api/games/unlearn", { game: g.game }), { "aria-label": `Forget the end of ${g.name}` })),
      (node, g) => name(node, g.name, `A match is over when I see: ${g.screens.join("; ")}`));

    $("night-form").hidden = !night.friends.length;
    $("night-none").hidden = Boolean(night.friends.length);
    options($("night-friend"), night.friends.map((f) => ({ value: f.id, text: f.name })));
    if (document.activeElement !== $("night-usual")) $("night-usual").value = night.at;
    keyed($("night-list"), night.rows, (r) => `${r.id} ${r.ask}`, nightLine, (node, r) => name(node, r.words, r.ask ? "They get your answer." : ""));

    options($("build-project"), build.projects.map((p, n) => ({ value: n, text: p })));
    $("build-form").hidden = !build.projects.length;
    $("build-none").hidden = Boolean(build.projects.length);
    setText($("build-now"), build.now ? `I'm building ${build.now} now.` : "");
    keyed($("build-jobs"), build.jobs, (j) => j.path, (j) => line(button("Stop", () => change("/api/games/build/stop", { path: j.path }), { "aria-label": `Don't build ${j.name}` })), (node, j) =>
      name(node, j.name, `${j.every ? "Every night" : "Tonight"}. ${j.scenes === null ? "I can't read its list of scenes." : j.scenes.length ? `Scenes: ${j.scenes.join(", ")}.` : "It has no scenes to build. Add them in Unity, under File, Build Settings."}`));
    if (document.activeElement !== $("build-hour")) $("build-hour").value = build.hour;
    $("build-gives-way").checked = build.gives_way;
    keyed($("build-list"), build.rows, (r) => `${r.id} ${r.folder} ${r.log}`, buildLine, (node, r) => name(node, r.words, [sentence(r.when), r.took && `it took ${count(r.took, "minute")}`, r.copy && "from a copy, because the project was open",
      r.scenes.length && `scenes: ${r.scenes.join(", ")}`].filter(Boolean).join(", ") + "."));

    $("desk-form").hidden = !state.windows;
    keyed($("desk-list"), desks, (d) => d.id, deskLine, (node, d) => name(node, d.name, d.windows.map((w) => w.name).join(", ")));
    for (const id of ["more-games", "game-night", "night-build", "desks"]) $(id).hidden = false;
  }, 8);

  function nightLine(row) {
    const answer = (yes) => () => change("/api/games/night/answer", { id: row.id, yes });
    if (row.ask) return line(button("Yes", answer(true)), button("No", answer(false)));
    return line(button("Cancel it", async () => {
      if (await confirmFirst("Cancel the game night?", "I tell your friend and take it off your calendar.", "Cancel it", () => call("/api/games/night/cancel", { id: row.id }))) again();
    }));
  }

  function buildLine(row) {
    const show = (what) => () => change("/api/games/build/show", { id: row.id, what });
    return line(...[row.errors.length ? button("What is wrong", () => openDialog({ title: "What is wrong", submit: null, cancel: "Close", body: [el("ul", { className: "lines" }, row.errors.map((e) => el("li", {}, el("div", {}, e))))] })) : null,
      row.folder ? button("Open folder", show("folder")) : null, row.log ? button("Open log", show("log")) : null].filter(Boolean));
  }

  function deskLine(row) {
    const node = line(button("Set up", () => change("/api/games/desk/use", { id: row.id }), { "aria-label": `Set up ${row.name}`, disabled: !state.windows }), button("Change", () => openDesk(node.item), { "aria-label": `Change ${row.name}` }),
      button("Delete", async () => {
        if (await confirmFirst(`Delete ${row.name}?`, "Your windows stay as they are.", "Delete", () => call("/api/games/desk/remove", { id: row.id }))) again();
      }, { className: "danger", "aria-label": `Delete ${row.name}` }));
    return node;
  }

  async function openDesk(desk) {
    const rest = el("input", { type: "checkbox", checked: desk.rest });
    const rows = desk.windows.map((w) => ({ keep: el("input", { type: "checkbox", checked: true }), page: w.browser ? el("input", { value: w.address, maxLength: 2000, placeholder: "youtube.com", "aria-label": `Page for ${w.name}`, className: "wide" }) : null, w }));
    await openDialog({ title: desk.name, body: [
      el("p", { className: "hint" }, "Take the tick away to leave a window out. For a browser you can give the page that it opens."),
      el("ul", { className: "lines" }, rows.map(({ keep, page, w }) => el("li", {}, el("div", {}, el("label", { className: "switch" }, keep, el("span", {}, w.title && w.title !== w.name ? `${w.name}: ${w.title}` : w.name)), page)))),
      el("label", { className: "switch" }, rest, el("span", {}, "Minimise everything else"))], run: async () => {
      await call("/api/games/desk/change", { id: desk.id, rest: rest.checked });
      for (let n = rows.length - 1; n >= 0; n--) {       // from the end, so that the numbers of the others stay
        const { keep, page, w } = rows[n];
        if (!keep.checked) await call("/api/games/desk/change", { id: desk.id, window: n, drop: true });
        else if (page && page.value.trim() !== w.address) await call("/api/games/desk/change", { id: desk.id, window: n, address: page.value });
      }
    } });
    again();
  }

  const send = (form, work) => { $(form).onsubmit = async (event) => { event.preventDefault(); if (await attempt(work)) again(); }; };
  $("hints-on").onchange = () => change("/api/games/hints", { on: $("hints-on").checked });
  send("games-form", () => call("/api/games/count", { count: Number($("games-count").value) }));
  $("games-stop").onclick = () => change("/api/games/count", { count: 0 });

  const plan = (at) => call("/api/games/night", { friend: $("night-friend").value, game: $("night-game").value, at });
  send("night-form", () => plan(new Date(`${$("night-day").value}T${$("night-time").value}`).getTime() / 1000));
  $("night-find").onclick = () => attempt(async () => {
    const { evenings, missing } = await call("/api/games/evenings", { friend: $("night-friend").value });
    setText($("night-missing"), missing || (evenings.length ? "You're both free then. Choose one, and I ask." : "You have no evening in common in the next two weeks."));
    keyed($("night-free"), evenings, (e) => e.at, (e) => button(e.words, async () => {
      if (await attempt(() => plan(e.at))) { $("night-free").replaceChildren(); setText($("night-missing"), ""); }
      again();
    }));
  });
  $("night-usual").onchange = () => change("/api/games/night/usual", { at: $("night-usual").value });
  $("night-downloads").onclick = () => change("/api/games/night/downloads", {});

  send("build-form", () => call("/api/games/build", { project: Number($("build-project").value), name: $("build-project").selectedOptions[0]?.textContent, every: $("build-every").checked }));
  $("build-hour").onchange = () => change("/api/games/build/when", { hour: Number($("build-hour").value) });
  $("build-gives-way").onchange = () => change("/api/games/build/when", { gives_way: $("build-gives-way").checked });

  send("desk-form", async () => { const answer = await call("/api/games/desk", { name: $("desk-name").value }); $("desk-form").reset(); return answer; });
}
