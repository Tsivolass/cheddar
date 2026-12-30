"use strict";
{
  // ---- a lost thing ---------------------------------------------------------------------------------

  const hunted = part("hunt", async () => {
    const { ready, search, claude } = await call("/api/hunt");
    if (!ready) throw new Error("not here");
    const places = search ? search.places : [];
    if (search) setText($("hunt-said"), search.seen || `Looking for your ${search.name}.`);
    else setText($("hunt-said"), "");
    keyed($("hunt-places"), places.map((p, n) => ({ ...p, n })), (p) => `${search.name}|${p.place}|${p.room}`, (p) => el("li", {},
      p.picture ? el("img", { className: "spot", alt: `The picture for ${p.place}`, src: picturePath(p.picture) }) : null,
      el("div", {}, el("strong"), el("span", { className: "hint" })),
      el("div", { className: "row" }, p.link ? el("a", { className: "button", href: "/" + p.link }, "See it go") : null,
        button("Found it here", (event) => found({ id: numberOf(event) })), button("Not there", (event) => act("/api/hunt/not", { id: numberOf(event) })))),
      (node, p) => {
        setText(node.querySelector("strong"), sentence(p.place + (p.room ? ` in the ${p.room}` : "")) + (p.no ? " (not there)" : ""));
        setText(node.querySelector(".hint"), p.why.map(sentence).join(". ") + ".");
        node.querySelector(".row").hidden = p.no;
      });
    $("hunt-now").hidden = !search;
    $("hunt-claude").hidden = !claude || !search || search.asked;
  }, 15);
  const numberOf = (event) => event.target.closest("li").item.n;
  const act = async (path, data) => { await attempt(() => call(path, data)); await hunted(); };
  const found = (data) => act("/api/hunt/found", data);
  $("hunt-form").onsubmit = (event) => {
    event.preventDefault();
    act("/api/hunt", { name: $("hunt-name").value });
  };
  $("hunt-found").onsubmit = (event) => {
    event.preventDefault();
    found({ place: $("hunt-where").value });
    $("hunt-where").value = "";
  };
  $("hunt-claude").onclick = async () => {
    $("hunt-claude").disabled = true;
    await act("/api/hunt/claude", {});
    $("hunt-claude").disabled = false;
  };

  // ---- furniture in a photo of the room -----------------------------------------------------------------

  const frame = $("furnish-frame"), shown = $("furnish-picture");
  const HELP = {
    floor: "Put a dot on each corner of the paper.",
    wall: "Put a dot on each corner of the paper, and the fifth where the wall meets the floor under it.",
    door: "Put a dot on each corner of the door.",
    door_straight: "Put one dot on the top of the door and one on its bottom.",
  };
  const START = {
    floor: [[0.4, 0.75], [0.6, 0.75], [0.6, 0.85], [0.4, 0.85]], wall: [[0.4, 0.3], [0.6, 0.3], [0.6, 0.45], [0.4, 0.45], [0.5, 0.8]],
    door: [[0.35, 0.15], [0.65, 0.15], [0.65, 0.85], [0.35, 0.85]], door_straight: [[0.5, 0.15], [0.5, 0.85]],
  };
  let points = [], marking = "", roomId = 0, version = "", file = "";
  const dots = [];

  function drawDots() {
    for (const dot of dots) dot.hidden = true;
    points.forEach(([x, y], i) => {
      let dot = dots[i];
      if (!dot) {
        dot = dots[i] = button("", null, { className: "dot", "aria-label": `Dot ${i + 1}` });
        const move = (to) => { points[i] = to; drawDots(); };
        dot.onpointerdown = (event) => { dot.setPointerCapture(event.pointerId); event.stopPropagation(); };
        dot.onpointermove = (event) => { if (dot.hasPointerCapture(event.pointerId)) move(within(frame, event)); };
        dot.onkeydown = (event) => {
          const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
          if (!step) return;
          event.preventDefault();
          move([points[i][0] + step[0] * 0.004, points[i][1] + step[1] * 0.004]);
        };
        frame.append(dot);
      }
      dot.hidden = false;
      Object.assign(dot.style, { left: x * 100 + "%", top: y * 100 + "%" });
    });
  }
  function mark(what, start, help) {
    marking = what;
    points = start.map((p) => [...p]);
    setText($("furnish-help"), help);
    $("furnish-measure").hidden = what !== "scale";
    $("furnish-fits").hidden = what !== "space";
    frame.classList.toggle("measured", true);
    drawDots();
  }
  const unmark = () => mark("", [], "");

  const reload = part("furnish", async () => {
    const now = await call("/api/furnish");
    if (!now.ready) throw new Error("not here");
    if (roomId !== now.room) unmark();
    roomId = now.room;
    $("furnish-work").hidden = !now.room;
    if (now.room && now.version !== version) shown.src = `/furnish.jpg?v=${encodeURIComponent(now.version)}`;
    version = now.version;
    $("furnish-save").href = `/furnish.jpg?v=${encodeURIComponent(version)}`;
    keyed($("furnish-cameras"), now.cameras, (name) => name, (name) => button(`Use the ${name} camera`, () => room({ camera: name })));
    frame.classList.toggle("measured", now.measured || Boolean(marking));
    keyed($("furnish-piece"), now.pieces, (p) => p.id, (p) => el("option", { value: p.id }), (o, p) => setText(o, `${p.name}, ${p.w} × ${p.h} × ${p.d} cm`));
    $("furnish-placed").hidden = !now.pieces.length;
    if (now.room && !now.measured && !marking) setText($("furnish-help"), "Press Put the dots, so that I know how big the room is.");
  });
  const send = async (path, data) => { const ok = await attempt(() => call(path, data)); await reload(); return ok; };

  async function room(data) {
    setText($("furnish-help"), "");
    await send("/api/furnish/room", data);
  }
  $("furnish-photo-go").onclick = () => $("furnish-photo").click();
  $("furnish-photo").onchange = async () => {
    const chosen = $("furnish-photo").files[0];
    $("furnish-photo").value = "";
    if (!chosen) return;
    await attempt(async () => {
      const head = new Uint8Array(await chosen.slice(0, 65536).arrayBuffer());
      await room({ photo: await photoFrom(chosen, 1600), head: btoa(head.reduce((all, byte) => all + String.fromCharCode(byte), "")) });
    });
  };

  $("furnish-how").onchange = () => {
    const how = $("furnish-how").value;
    $("furnish-sheet-row").hidden = how !== "floor" && how !== "wall";
    $("furnish-door-row").hidden = how === "floor" || how === "wall";
    unmark();
  };
  $("furnish-mark").onclick = () => mark("scale", START[$("furnish-how").value], HELP[$("furnish-how").value]);
  $("furnish-measure").onclick = async () => {
    const data = { how: $("furnish-how").value, points, sheet: $("furnish-sheet").value, door: Number($("furnish-door").value.replace(",", ".")) };
    try {
      const { warning } = await call("/api/furnish/measure", data);
      unmark();
      await reload();
      setText($("furnish-help"), warning || "Done. Now add the furniture.");
    } catch (error) {
      setText($("furnish-help"), error.message);
    }
  };

  // Where a piece stands: where the finger is. One request at a time, the newest place wins.
  let wanted = null, moving = false;
  async function moveTo(place) {
    wanted = place;
    if (moving) return;
    moving = true;
    while (wanted) {
      const [x, y] = wanted;
      wanted = null;
      await send("/api/furnish/move", { id: Number($("furnish-piece").value), x, y });
    }
    moving = false;
  }
  const places = () => !marking && !$("furnish-placed").hidden;
  frame.onpointerdown = (event) => {
    if (!places() || event.button) return;
    frame.setPointerCapture(event.pointerId);
    moveTo(within(frame, event));
  };
  frame.onpointermove = (event) => { if (places() && frame.hasPointerCapture(event.pointerId)) moveTo(within(frame, event)); };

  $("furnish-remove").onclick = () => send("/api/furnish/remove", { id: Number($("furnish-piece").value) });
  $("furnish-clear").onclick = async () => {
    if (await confirmFirst("Delete the room and the furniture?", "The photos go too.", "Delete", () => call("/api/furnish/clear", {}))) await reload();
  };
  $("furnish-space").onclick = () => mark("space", [[0.3, 0.85], [0.7, 0.85]], "Put the two dots on the floor, at the left and the right end of the space.");
  $("furnish-fits").onclick = async () => {
    try {
      setText($("furnish-answer"), (await call("/api/furnish/fit", { points, id: Number($("furnish-piece").value) })).text);
      unmark();
    } catch (error) {
      setText($("furnish-answer"), error.message);
    }
  };

  // The picture of the furniture: from a file or a shop, a box around it if need be, and its sizes.
  const crop = drawable($("furnish-crop"));
  function offer(data, name = "", sizes = {}) {
    file = data;
    $("furnish-preview").src = "data:image/png;base64," + data;
    crop.set(null);
    $("furnish-name").value = name;
    for (const side of ["w", "h", "d"]) $("furnish-" + side).value = sizes[side] ?? "";
    $("furnish-new").hidden = false;
  }
  $("furnish-file-go").onclick = () => $("furnish-file").click();
  $("furnish-file").onchange = () => {
    const chosen = $("furnish-file").files[0];
    $("furnish-file").value = "";
    if (!chosen) return;
    const reader = new FileReader();
    reader.onload = () => offer(reader.result.split(",")[1]);
    reader.readAsDataURL(chosen);
  };
  $("furnish-shop").onsubmit = async (event) => {
    event.preventDefault();
    setText($("furnish-help"), "Reading the page");
    try {
      const got = await call("/api/furnish/look", { link: $("furnish-link").value });
      offer(got.file, got.name, got.sizes);
      setText($("furnish-help"), "Check the sizes before you put it in.");
    } catch (error) {
      setText($("furnish-help"), error.message);
    }
  };
  $("furnish-add").onsubmit = async (event) => {
    event.preventDefault();
    const number = (id) => Number($(id).value.replace(",", "."));
    const data = { file, name: $("furnish-name").value, w: number("furnish-w"), h: number("furnish-h"), d: number("furnish-d"), ...(crop.box ? { box: crop.box } : {}) };
    if (await send("/api/furnish/piece", data)) {
      $("furnish-new").hidden = true;
      $("furnish-link").value = "";
    }
  };

  // ---- while you are away --------------------------------------------------------------------------------

  const away = part("pretend", async () => {
    const now = await call("/api/pretend");
    if (!now.ready) throw new Error("not here");
    setText($("pretend-now"), !now.on ? "" : `${now.started ? "I'm pretending now" : "I'll start once everybody has left"}, until ${now.until} at the latest.`);
    $("pretend-go").hidden = now.on;
    $("pretend-stop").hidden = !now.on;
    keyed($("pretend-tonight"), now.tonight.length ? now.tonight : ["Nothing, no light is usually on tonight."], (line) => line, (line) => el("li", {}, el("div", {}, line)));
    $("pretend-learn").checked = now.learn;
    setText($("pretend-learned"), now.learn ? `I have ${count(now.evenings, "day")} noted. I keep four weeks, only times and lights.` : "Without this I make up a plain evening.");
    $("pretend-tv").checked = now.tv;
    $("pretend-tv-row").hidden = !now.tv_there;
    $("pretend-lamps").hidden = !now.lamps.length;
    keyed($("pretend-lamps"), [{ name: "" }, ...now.lamps], (l) => l.name, (l) => (l.name ? el("label", { className: "switch" }, el("input", { type: "checkbox", value: l.name, onchange: choose }), el("span", {}, l.name)) : el("legend", {}, "Lights I may use")),
      (node, l) => { if (l.name) node.querySelector("input").checked = l.chosen; });
  }, 30);
  const change = async (path, data) => { await attempt(() => call(path, data)); await away(); };
  const choose = () => change("/api/pretend/set", { lamps: [...$("pretend-lamps").querySelectorAll("input:checked")].map((box) => box.value) });
  $("pretend-go").onclick = () => change("/api/pretend", { on: true, until: $("pretend-until").value });
  $("pretend-stop").onclick = () => change("/api/pretend", { on: false });
  $("pretend-learn").onchange = () => change("/api/pretend/set", { learn: $("pretend-learn").checked });
  $("pretend-tv").onchange = () => change("/api/pretend/set", { tv: $("pretend-tv").checked });
}
