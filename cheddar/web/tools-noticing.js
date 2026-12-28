"use strict";
{
  // ---- watches ----------------------------------------------------------------------------------

  const watches = part("watches", async () => {
    const got = await call("/api/watches");
    keyed($("watch-list"), got.watches, (w) => w.id, (w) => {
      const picture = el("img", { alt: "", className: "spot" });
      return el("li", {}, picture, el("div", {}, el("strong"), el("span", { className: "hint" })),
        button("Stop", async () => { await attempt(() => call("/api/watch/remove", { id: w.id })); watches(); }, { "aria-label": `Stop watching: ${w.words}` }));
    }, (node, w) => {
      node.firstChild.src = `/watch.jpg?id=${encodeURIComponent(w.id)}&at=${Date.now()}`;
      node.firstChild.hidden = got.ghost;
      setText(node.querySelector("strong"), w.words);
      setText(node.querySelector("span"), `${w.camera}, since ${w.since}`);
    });
    $("watch-go").disabled = got.ghost || !got.camera;
  }, 5);
  $("watch-form").onsubmit = async (event) => {
    event.preventDefault();
    const go = $("watch-go");
    go.disabled = true;
    const done = await attempt(() => call("/api/watch/add", { words: $("watch-words").value }));
    go.disabled = false;
    if (!done) return;
    $("watch-words").value = "";
    watches();
  };

  // ---- the guide --------------------------------------------------------------------------------

  const guide = part("guide", async () => {
    const got = await call("/api/guide"), g = got.guide, on = Boolean(g && g.open);
    $("guide-now").hidden = !on;
    $("guide-again").hidden = !g || on;
    $("guide-form").hidden = on;
    $("guide-key").hidden = got.claude;
    $("guide-start").disabled = !got.claude || got.writing;
    $("guide-look-row").hidden = !got.camera;
    $("guide-look").checked = got.look;
    if (!g) return;
    setText($("guide-last"), g.title);
    setText($("guide-title"), g.title);
    setText($("guide-count"), g.at < 0 ? count(g.steps, "step") : `Step ${g.at + 1} of ${g.steps}`);
    const warning = g.at < 0 ? g.first : g.warning;
    setText($("guide-warning"), warning);
    $("guide-warning").hidden = !warning;
    setText($("guide-do"), g.at < 0 ? (g.tools.length ? `You need: ${g.tools.join(", ")}` : "You need no tools.") : g.do);
    setText($("guide-done"), g.done ? `Done when: ${g.done}` : "");
    setText($("guide-next"), g.at + 1 === g.steps ? "Finish" : "Next");
    $("guide-back").disabled = g.at < 0;
  }, 3);
  for (const [id, way] of [["guide-next", "next"], ["guide-back", "back"], ["guide-stop", "stop"], ["guide-open", "open"]]) {
    $(id).onclick = async () => { await attempt(() => call("/api/guide/go", { way })); guide(); };
  }
  $("guide-look").onchange = async () => { await attempt(() => call("/api/guide/look", { on: $("guide-look").checked })); guide(); };
  $("guide-form").onsubmit = async (event) => {
    event.preventDefault();
    const start = $("guide-start");
    start.disabled = true;
    setText(start, "Writing");
    if (await attempt(() => call("/api/guide/start", { wish: $("guide-wish").value }))) $("guide-wish").value = "";
    setText(start, "Write the steps");
    guide();
  };

  // ---- falling asleep ---------------------------------------------------------------------------

  const asleep = part("asleep", async () => { $("asleep-on").checked = (await call("/api/asleep")).on; });
  $("asleep-on").onchange = async () => { await attempt(() => call("/api/asleep", { on: $("asleep-on").checked })); asleep(); };

  // ---- medicine ---------------------------------------------------------------------------------

  const HOW = [["", "Not known"], ["taken", "Taken"], ["skipped", "Skipped"]];
  const pick = (options, value, label, change) => {
    const node = el("select", { "aria-label": label, onchange: () => change(node.value) }, ...options.map(([v, words]) => el("option", { value: v }, words)));
    node.value = value;
    return node;
  };
  const medicine = part("medicine", async () => {
    const got = await call("/api/medicine");
    if ($("medicine-list").contains(document.activeElement) && document.activeElement.tagName === "SELECT") return;     // somebody is choosing
    const open = new Set([...$("medicine-list").querySelectorAll("details[open]")].map((d) => d.dataset.id));
    $("medicine-list").replaceChildren(...got.medicines.map((m) => {
      const change = (path, data) => async () => { await attempt(() => call(path, data)); document.activeElement?.blur(); medicine(); };
      const title = m.title + (m.who ? `, ${m.who}` : "");
      const things = [["", "No box chosen"], ...[...new Set([m.thing, ...got.things])].filter(Boolean).map((t) => [t, t])];
      const history = el("details", { open: open.has(String(m.id)) }, el("summary", {}, "The last 14 days"),
        el("ul", { className: "lines" }, ...m.history.map((h) => el("li", {}, el("div", {}, el("strong", {}, h.date), el("span", { className: "hint" }, h.words)),
          pick(HOW, h.how, `${m.name}, ${h.date}, ${h.time}`, (how) => change("/api/medicine/mark", { id: m.id, day: h.day, time: h.time, how })())))));
      history.dataset.id = m.id;
      return el("div", { className: "gap" }, el("div", { className: "row" }, el("strong", {}, title), el("span", { className: "hint" }, [m.times || "No reminders", m.days].filter(Boolean).join(", ")),
        pick(things, m.thing, `Box of ${m.name}`, (thing) => change("/api/medicine/thing", { id: m.id, thing })()),
        button("Delete", () => confirmFirst(`Delete ${m.name}?`, "What you said about it goes too.", "Delete", async () => { await call("/api/medicine/remove", { id: m.id }); medicine(); }), { className: "danger", "aria-label": `Delete ${m.name}` })),
        history);
    }));
  }, 30);
  $("medicine-form").onsubmit = async (event) => {
    event.preventDefault();
    const done = await attempt(() => call("/api/medicine/add", { name: $("medicine-name").value, times: $("medicine-times").value }));
    if (!done) return;
    $("medicine-form").reset();
    medicine();
  };
}
