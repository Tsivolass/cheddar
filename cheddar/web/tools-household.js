"use strict";
{
  const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), buttons.length > 1 ? el("div", { className: "row tight" }, buttons) : buttons);
  const words = (node, title, hint) => { setText(node.querySelector("strong"), title); setText(node.querySelector(".hint"), hint); };
  const does = (again, path, data) => async () => { await attempt(() => call(path, data)); again(); };
  /** Sends what was typed, and empties the form if that worked. */
  const sends = (form, path, data, again) => {
    $(form).onsubmit = async (event) => {
      event.preventDefault();
      if (await attempt(() => call(path, data()))) $(form).reset();
      again();
    };
  };

  /** Draw a box on what a camera sees now. `save(still, box, name)` keeps it. */
  async function drawOn(title, cameras, save, name = null) {
    let still = null;
    const image = el("img", { alt: "The picture to draw on", draggable: false }), draw = drawable(el("div", { className: "drawing" }, image));
    const says = el("p", { className: "hint", role: "status" }, "Drag a box around it. Pull the corners to adjust it.");
    const pick = async (camera) => {
      draw.set(null);
      try {
        const live = await call("/api/live?camera=" + encodeURIComponent(camera));
        still = live.still;
        image.src = "/api/still/" + live.still;
      } catch (error) {
        setText(says, error.message);
      }
    };
    const which = el("select", { id: "draw-camera", onchange: () => pick(which.value) }, cameras.map((c) => el("option", { value: c }, c)));
    pick(cameras[0]);
    return openDialog({ title, wide: true, submit: "Save", body: [
      name && el("div", { className: "row" }, el("label", { htmlFor: name.id }, "Name"), name),
      cameras.length > 1 && el("div", { className: "row" }, el("label", { htmlFor: "draw-camera" }, "Camera"), which), image.parentNode, says].filter(Boolean),
    run: async () => {
      if (!draw.box) throw new Error("Drag a box around it first.");
      await save(still, draw.box, name?.value);
    } });
  }

  // ---- packing ----------------------------------------------------------------------------------

  let packed = null;
  const packing = part("packing", async () => {
    const got = packed = await call("/api/packing"), open = got.open;
    $("packing-open").hidden = !open;
    $("packing-start").hidden = Boolean(open);
    if (open) {
      const listed = open.items.filter((i) => !i.extra), done = listed.filter((i) => i.packed >= i.n).length;
      setText($("packing-title"), [open.place || "My list", open.day].filter(Boolean).join(", ") + (listed.length ? `: ${done} of ${listed.length}` : ""));
      keyed($("packing-items"), open.items, (i) => i.name, (i) => {
        const tick = el("input", { type: "checkbox", onchange: () => does(packing, "/api/packing/tick", { name: i.name, off: !tick.checked })() });
        return el("li", {}, el("label", {}, tick, el("span", {}, el("strong"), el("span", { className: "hint" }))),
          button("Remove", does(packing, "/api/packing/remove", { name: i.name }), { "aria-label": `Take ${i.name} off the list` }));
      }, (node, i) => {
        const tick = node.querySelector("input");
        words(node, i.n > 1 ? `${i.n} ${i.name}` : i.name, [i.n > 1 && i.packed && i.packed < i.n && `${i.packed} packed`, i.seen && "I think, I saw it go in", i.extra && "not on your list"].filter(Boolean).join(", "));
        tick.checked = i.packed >= i.n;
        tick.indeterminate = i.packed > 0 && i.packed < i.n;
        node.classList.toggle("done", i.packed >= i.n);
      });
      const chosen = got.bags.find((b) => b.chosen);
      setText($("packing-which"), !got.camera ? "" : chosen ? `I'm watching the ${chosen.name}.` : open.bag ? "I'm watching the bag that you showed me." : got.bags.length === 1 ? `I see a ${got.bags[0].name}. Is it another one?` : got.bags.length ? "I see several bags. Which one is it?" : "I don't see a bag yet.");
      $("packing-bag").hidden = !got.camera;
    }
    $("packing-ask-row").hidden = !got.camera || !got.claude;
    $("packing-how").hidden = !got.camera;
    $("packing-ask").checked = got.pictures;
    $("packing-before").hidden = !got.old.length;
    keyed($("packing-old"), got.old, (o) => o.id, (o) => line(button("Use again", does(packing, "/api/packing/reuse", { id: o.id })),
      button("Delete", does(packing, "/api/packing/delete", { id: o.id }), { className: "danger", "aria-label": `Delete the list ${o.place}` })), (node, o) => words(node, [o.place || "A list", o.at].join(", "), o.items.join(", ")));
  }, 4);
  sends("packing-start", "/api/packing/begin", () => ({ place: $("packing-place").value }), packing);
  sends("packing-form", "/api/packing/add", () => ({ words: $("packing-words").value }), packing);
  $("packing-close").onclick = does(packing, "/api/packing/close", {});
  $("packing-ask").onchange = () => does(packing, "/api/packing/pictures", { on: $("packing-ask").checked })();
  $("packing-draw").onclick = async () => {
    const others = packed.bags.filter((b) => !b.chosen);
    if (others.length) {
      openMenu("Which bag is it?", [...others.map((b) => ({ text: `${sentence(b.name)}, ${b.camera}`, run: does(packing, "/api/packing/bag", { id: b.id }) })), { text: "Draw a box around it", run: drawBag }], $("packing-draw"));
    } else drawBag();
  };
  async function drawBag() {
    const { cameras } = await call("/api/openings");
    if (await drawOn("Which bag are you packing?", cameras, (still, box) => call("/api/packing/bag", { still, box }))) packing();
  }

  // ---- laundry ----------------------------------------------------------------------------------

  const laundry = part("laundry", async () => {
    const got = await call("/api/laundry");
    setText($("laundry-now"), got.words);
    $("laundry-now").hidden = $("laundry-out").hidden = !got.words;
    if (document.activeElement !== $("laundry-minutes")) $("laundry-minutes").value = got.minutes;
    $("laundry-before").hidden = !got.old.length;
    keyed($("laundry-old"), got.old, (o) => o.id, (o) => line(button("Delete", does(laundry, "/api/laundry/remove", { id: o.id }), { className: "danger", "aria-label": `Delete the wash with ${o.things[0]}` })),
      (node, o) => words(node, sentence(o.things.join(", ")), o.since));
  }, 30);
  sends("laundry-form", "/api/laundry/on", () => ({ things: $("laundry-things").value }), laundry);
  $("laundry-out").onclick = does(laundry, "/api/laundry/out", {});
  $("laundry-minutes").onchange = () => does(laundry, "/api/laundry/minutes", { minutes: Math.round(Number($("laundry-minutes").value)) })();

  // ---- what goes off ----------------------------------------------------------------------------

  const fresh = part("fresh", async () => {
    const got = await call("/api/fresh");
    $("fresh-say").checked = got.on;
    keyed($("fresh-list"), got.food, (f) => f.id, (f) => line(button("Gone", does(fresh, "/api/fresh/remove", { id: f.id }), { "aria-label": `${f.name} is gone` })), (node, f) => {
      words(node, f.name, [f.past ? `${f.about ? "about " : ""}${f.day}` : `by ${f.about ? "about " : ""}${f.day}`, f.dont && "don't eat it any more"].filter(Boolean).join(", "));
      node.classList.toggle("due", f.past || f.today);
    });
  }, 60);
  sends("fresh-form", "/api/fresh/add", () => ({ name: $("fresh-name").value, day: $("fresh-day").value }), fresh);
  $("fresh-say").onchange = () => does(fresh, "/api/fresh/say", { on: $("fresh-say").checked })();
  $("fresh-go").onclick = () => $("fresh-photo").click();
  $("fresh-photo").onchange = async () => {
    const [file] = $("fresh-photo").files;
    $("fresh-photo").value = "";
    if (!file) return;
    $("fresh-go").disabled = true;
    await attempt(async () => {
      $("fresh-day").value = (await call("/api/fresh/photo", { photo: await photoFrom(file, 2000) })).day;
      notice("Is that the date? Then press Add.");
    });
    $("fresh-go").disabled = false;
    if (!$("fresh-name").value) $("fresh-name").focus();
  };

  // ---- open or closed ---------------------------------------------------------------------------

  let cameras = [];
  const openings = part("openings", async () => {
    const got = await call("/api/openings");
    cameras = got.cameras;
    $("opening-new").disabled = got.ghost || !cameras.length;
    keyed($("opening-list"), got.places, (p) => p.id, (p) => {
      const on = el("input", { type: "checkbox", onchange: () => keep() }), at = el("input", { type: "time", value: p.at, "aria-label": `When to look at the ${p.name}`, onchange: () => keep() });
      const keep = does(() => openings(), "/api/opening/watch", { id: p.id, get on() { return on.checked; }, get at() { return at.value; } });
      const teach = (open) => does(openings, "/api/opening/teach", { id: p.id, open });
      return el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" }),
        el("div", { className: "row" }, button("It's closed now", teach(false)), button("It's open now", teach(true)),
          button("Delete", () => confirmFirst(`Delete ${p.name}?`, "The pictures of it go too.", "Delete", async () => { await call("/api/opening/remove", { id: p.id }); openings(); }), { className: "danger", "aria-label": `Delete ${p.name}` })),
        el("label", { className: "switch" }, on, el("span", {}, "Tell me if it's open when I leave, go to bed or it's going to rain, and every day at")), at));
    }, (node, p) => {
      words(node, p.state ? `${p.name}: ${p.state.toLowerCase()}` : p.name, `${p.camera}, ${count(p.closed, "picture")} closed and ${p.open} open`);
      const [on, at] = node.querySelectorAll("input");
      on.checked = p.watch;
      if (document.activeElement !== at) at.value = p.at;
    });
  }, 15);
  $("opening-new").onclick = async () => {
    const name = el("input", { id: "opening-name", maxLength: 40, required: true, autocomplete: "off", placeholder: "window" });
    const saved = await drawOn("Where is it?", cameras, async (still, box, called) => notice((await call("/api/opening/add", { still, box, name: called })).text), name);
    if (saved) openings();
  };

  // ---- tidy -------------------------------------------------------------------------------------

  const NS = "http://www.w3.org/2000/svg";
  /** The points of the last weeks as a line, 10 at the top. */
  function history(points) {
    const svg = document.createElementNS(NS, "svg"), path = document.createElementNS(NS, "polyline");
    svg.setAttribute("viewBox", "0 0 300 60");
    svg.setAttribute("class", "history");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", `The last points: ${points.slice(-7).map((p) => p.points).join(", ")}`);
    path.setAttribute("points", points.map((p, i) => `${(5 + 290 * i / Math.max(1, points.length - 1)).toFixed(1)},${55 - 5 * p.points}`).join(" "));
    svg.append(path);
    return svg;
  }
  const tidy = part("tidy", async () => {
    const got = await call("/api/tidy");
    $("tidy-weekly").checked = got.weekly;
    if ($("tidy-room").children.length !== got.choices.length) $("tidy-room").replaceChildren(...got.choices.map((r) => el("option", { value: r }, sentence(r))));
    $("tidy-keep").disabled = got.ghost || !got.choices.length;
    $("tidy-rooms").replaceChildren(...got.rooms.map((r) => el("div", { className: "tidy" }, el("strong", {}, sentence(r.room) + ". "), el("span", { className: "hint" }, `Tidy ${r.since}` + (r.points.length ? `, last ${r.points.at(-1).points} of 10` : "")),
      r.points.length > 1 && history(r.points), el("div", { className: "row" }, button("How tidy is it?", does(tidy, "/api/tidy/rate", { room: r.room })),
        button("Forget", does(tidy, "/api/tidy/forget", { room: r.room }), { className: "danger", "aria-label": `Forget how the ${r.room} looks tidy` })))));
  });
  $("tidy-keep").onclick = () => does(tidy, "/api/tidy/keep", { room: $("tidy-room").value })();
  $("tidy-weekly").onchange = () => does(tidy, "/api/tidy/weekly", { on: $("tidy-weekly").checked })();
}
