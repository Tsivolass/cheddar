"use strict";
{
  /** A button that opens the camera or the photos of a phone, and what to do with the photo. */
  const photo = (name, work) => {
    const go = $(name + "-go"), input = $(name + "-photo");
    go.onclick = () => input.click();
    input.onchange = async () => {
      const file = input.files[0];
      input.value = "";
      if (!file) return;
      go.disabled = true;
      try {
        await work(file);
      } finally {
        go.disabled = false;
      }
    };
  };

  // ---- do I have this already? -----------------------------------------------------------------

  let named = "";
  part("owned", async () => { if (!(await call("/api/fit")).ready) throw new Error("not here"); });
  photo("owned", async (file) => {
    for (const id of ["owned-picture", "owned-what", "owned-more"]) $(id).hidden = true;
    setText($("owned-shops-said"), "");
    setText($("owned-answer"), "Looking");
    try {
      const found = await call("/api/owned/look", { photo: await photoFrom(file, 1600) });
      setText($("owned-answer"), found.text);
      setText($("owned-what"), found.what);
      $("owned-what").hidden = !found.what;
      named = found.name;
      $("owned-more").hidden = !named;
      if (found.picture) {
        $("owned-picture").firstChild.src = picturePath(found.picture);
        $("owned-picture").onclick = () => viewPicture(picturePath(found.picture), "The one you have");
        $("owned-picture").hidden = false;
      }
    } catch (error) {
      setText($("owned-answer"), error.message);
    }
  });
  $("owned-shops").onclick = async () => {
    $("owned-shops").disabled = true;
    setText($("owned-shops-said"), "Looking for shops");
    try {
      setText($("owned-shops-said"), (await call("/api/owned/shops", { name: named })).text);
    } catch (error) {
      setText($("owned-shops-said"), error.message);
    }
    $("owned-shops").disabled = false;
  };

  // ---- measuring on a photo -------------------------------------------------------------------------

  const SIDES = ["width", "height", "depth"];
  const picture = $("fit-picture"), near = $("fit-near"), frame = $("fit-frame");
  let shot = null;        // {photo, head, image, found}: the photo and what the card in it says
  let card = [], ends = [];       // the corners of the card and the ends of the lines, as shares of the photo
  const dots = [];

  const inside = (v) => Math.max(0, Math.min(1, v));
  const put = (m, [x, y]) => {
    const w = m[6] * x + m[7] * y + m[8];
    return [(m[0] * x + m[1] * y + m[2]) / w, (m[3] * x + m[4] * y + m[5]) / w];
  };
  const far = (m, a, b) => {
    const p = put(m, a), q = put(m, b);
    return Math.hypot(p[0] - q[0], p[1] - q[1]);
  };
  /** The same sum as `length` in measure.py: {mm, off} between two places on the photo. */
  function long([a, b]) {
    const { maps, width, height, handle, lens } = shot.found;
    a = [a[0] * width, a[1] * height];
    b = [b[0] * width, b[1] * height];
    const best = maps[0][1], mm = far(best, a, b), apart = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1e-9;
    const step = [0, 1].map((i) => ((b[i] - a[i]) / apart) * handle * Math.max(width, height));
    let spread = (lens * mm) ** 2 + (far(best, [a[0] + step[0], a[1] + step[1]], b) - mm) ** 2 + (far(best, a, [b[0] + step[0], b[1] + step[1]]) - mm) ** 2;
    for (const [weight, m] of maps) spread += weight * (far(m, a, b) - mm) ** 2;
    return { mm, off: 2 * Math.sqrt(spread) };
  }
  const words = ({ mm, off }) => (off < 10 ? `${(mm / 10).toFixed(1).replace(".0", "")} cm, give or take ${Math.ceil(off)} mm` : `${Math.round(mm / 10)} cm, give or take ${Math.ceil(off / 10 - 0.05)}`);
  const lines = () => (ends.length > 2 ? [ends.slice(0, 2), ends.slice(2)] : [ends]);

  function draw() {
    const paper = picture.getContext("2d"), { width, height } = picture, unit = Math.max(width, height) / 400;
    const stroke = (points, colour, close) => {
      for (const [thick, ink] of [[5, "#0009"], [2.5, colour]]) {
        paper.beginPath();
        points.forEach(([x, y], i) => (i ? paper.lineTo(x * width, y * height) : paper.moveTo(x * width, y * height)));
        if (close) paper.closePath();
        paper.lineWidth = thick * unit;
        paper.strokeStyle = ink;
        paper.stroke();
      }
    };
    paper.drawImage(shot.image, 0, 0, width, height);
    stroke(card, "#338ced", true);
    const lengths = shot.found ? lines().map(long) : [];
    if (shot.found) lines().forEach((line) => stroke(line, "#f5b83d"));
    const good = lengths.every(({ mm }) => Number.isFinite(mm) && mm < 100000);
    setText($("fit-length"), !lengths.length ? "" : !good ? "That's too far from the card to measure." : lengths.length > 1 ? lengths.map((l, i) => `Line ${i + 1}: ${words(l)}`).join(". ") : words(lengths[0]));
    [...card, ...(shot.found ? ends : [])].forEach(([x, y], i) => Object.assign(dots[i].style, { left: x * 100 + "%", top: y * 100 + "%" }));
    dots.forEach((dot, i) => { dot.hidden = i >= card.length + (shot.found ? ends.length : 0); });
  }

  /** What is under the finger, larger. */
  function magnify([x, y]) {
    const paper = near.getContext("2d"), wide = Math.max(picture.width, picture.height) * 0.07;
    near.hidden = false;
    near.classList.toggle("right", x < 0.45 && y < 0.5);
    paper.fillStyle = "#000";
    paper.fillRect(0, 0, 120, 120);
    paper.drawImage(shot.image, (x * picture.width - wide / 2) * shot.scale, (y * picture.height - wide / 2) * shot.scale, wide * shot.scale, wide * shot.scale, 0, 0, 120, 120);
    paper.strokeStyle = "#f5b83d";
    paper.lineWidth = 1.5;
    paper.beginPath();
    for (const line of [[60, 44, 60, 76], [44, 60, 76, 60]]) { paper.moveTo(line[0], line[1]); paper.lineTo(line[2], line[3]); }
    paper.stroke();
  }

  function move(i, to) {
    const place = to.map(inside);
    if (i < 4) card[i] = place; else ends[i - 4] = place;
    draw();
  }
  let settling = null;
  function moved(i) {
    near.hidden = true;
    if (i >= 4) return;
    clearTimeout(settling);
    settling = setTimeout(() => attempt(() => ask(card)), 250);     // the corners of the card moved, so everything else changes too
  }
  for (let i = 0; i < 8; i += 1) {
    const dot = button("", null, { className: i < 4 ? "dot of-card" : "dot", "aria-label": i < 4 ? `Corner ${i + 1} of the card` : `End ${(i % 2) + 1} of line ${i < 6 ? 1 : 2}` });
    let grip = null;
    const at = () => (i < 4 ? card[i] : ends[i - 4]);
    dot.onpointerdown = (event) => {
      const [x, y] = at(), area = picture.getBoundingClientRect();
      grip = [event.clientX / area.width - x, event.clientY / area.height - y];
      dot.setPointerCapture(event.pointerId);
      magnify(at());
    };
    dot.onpointermove = (event) => {
      if (!grip) return;
      const area = picture.getBoundingClientRect();
      move(i, [event.clientX / area.width - grip[0], event.clientY / area.height - grip[1]]);
      magnify(at());
    };
    dot.onpointerup = dot.onpointercancel = () => { if (grip) { grip = null; moved(i); } };
    dot.onkeydown = (event) => {
      const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key];
      if (!step) return;
      event.preventDefault();
      const much = event.shiftKey ? 10 : 1;
      move(i, [at()[0] + (step[0] * much) / picture.width, at()[1] + (step[1] * much) / picture.height]);
      magnify(at());
      moved(i);
    };
    dot.onblur = () => { near.hidden = true; };
    dot.hidden = true;
    dots.push(dot);
    frame.append(dot);
  }

  /** Let Cheddar find the card, or measure with the corners that were put on it. */
  async function ask(corners) {
    const asked = shot, found = await call("/api/fit/card", { photo: shot.photo, head: shot.head, ...(corners ? { corners } : {}) });
    if (shot !== asked) return;
    if (found.found) {
      shot.found = found;
      card = found.corners;
      setText($("fit-help"), found.sure ? "Drag the yellow dots to the two ends of what you want to measure. If the blue line isn't on the edge of the card, drag its corners there."
        : "Is that your card? If not, drag the blue dots to its four corners. Then drag the yellow dots to the two ends of what you want to measure.");
    } else {
      setText($("fit-help"), "I don't see the card. Drag the blue dots to its four corners.");
    }
    draw();
  }

  photo("fit", async (file) => {
    setText($("fit-help"), "Looking for the card");
    try {
      const sent = await photoFrom(file, 2400), image = el("img", { src: "data:image/jpeg;base64," + sent });
      const head = new Uint8Array(await file.slice(0, 65536).arrayBuffer());
      await image.decode();
      shot = { photo: sent, head: btoa(head.reduce((all, byte) => all + String.fromCharCode(byte), "")), image, found: null };
      const scale = Math.min(1, 1400 / Math.max(image.naturalWidth, image.naturalHeight));
      picture.width = Math.round(image.naturalWidth * scale);
      picture.height = Math.round(image.naturalHeight * scale);
      shot.scale = image.naturalWidth / picture.width;
      card = [[0.35, 0.4], [0.65, 0.4], [0.65, 0.6], [0.35, 0.6]];
      ends = [[0.25, 0.75], [0.75, 0.75]];
      second(false);
      $("fit-work").hidden = false;
      await ask();
    } catch (error) {
      setText($("fit-help"), error.message);
    }
  });

  function second(on) {
    ends = on ? [...ends, [0.5, 0.3], [0.5, 0.7]] : ends.slice(0, 2);
    setText($("fit-line"), on ? "Only one line" : "Add a second line");
    setText($("fit-one-label"), on ? "Line 1 is the" : "This is the");
    $("fit-two").hidden = $("fit-two-label").hidden = !on;
  }
  $("fit-line").onclick = () => { second(ends.length < 4); draw(); };
  const drop = () => { shot = null; $("fit-work").hidden = true; setText($("fit-help"), ""); $("fit-name").value = ""; };
  $("fit-drop").onclick = drop;
  $("fit-save").onsubmit = async (event) => {
    event.preventDefault();
    const sides = {}, chosen = [$("fit-one").value, $("fit-two").value];
    if (!shot.found) return notice("Drag the blue dots to the four corners of the card first.");
    if (ends.length > 2 && chosen[0] === chosen[1]) return notice("Choose a different side for line 2.");
    lines().forEach((line, i) => { sides[chosen[i]] = long(line); });
    if (await attempt(() => call("/api/fit/keep", { name: $("fit-name").value, sides, photo: shot.photo, corners: card }))) {
      drop();
      reload();
    }
  };

  // ---- the sizes that are known -----------------------------------------------------------------------------

  const options = (node, rows) => keyed(node, rows, (r) => r.id, (r) => el("option", { value: r.id }), (option, r) => setText(option, r.name.charAt(0).toLowerCase() + r.name.slice(1)));
  const reload = part("fit", async () => {
    const { ready, rows } = await call("/api/fit");
    if (!ready) throw new Error("not here");
    $("fit-check").hidden = rows.length < 2;
    options($("fit-thing"), rows);
    options($("fit-space"), rows);
    if (rows.length > 1 && $("fit-thing").value === $("fit-space").value) $("fit-space").value = rows.find((r) => String(r.id) !== $("fit-thing").value).id;
    keyed($("fit-list"), rows, (r) => r.id, (r) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      r.picture ? button("Photo", () => viewPicture(picturePath(r.picture), r.name)) : null,
      button("Delete", async () => { if (await confirmFirst(`Delete the size of ${the(r.name.toLowerCase())}?`, "Its photo goes too.", "Delete", () => call("/api/fit/remove", { id: r.id }))) reload(); },
        { className: "danger", "aria-label": `Delete ${r.name}` })),
      (node, r) => {
        setText(node.querySelector("strong"), r.name);
        setText(node.querySelector(".hint"), SIDES.filter((s) => r.sides[s]).map((s) => `${sentence(s)} ${r.sides[s]}`).join(". "));
      });
  });
  $("fit-check").onsubmit = async (event) => {
    event.preventDefault();
    try {
      setText($("fit-answer"), (await call("/api/fit/check", { thing: Number($("fit-thing").value), space: Number($("fit-space").value) })).text);
    } catch (error) {
      setText($("fit-answer"), error.message);
    }
  };
  $("fit-type").onsubmit = async (event) => {
    event.preventDefault();
    const sides = {};
    for (const side of SIDES) {
      const typed = $("fit-" + side).value.trim().replace(",", ".");
      if (!typed) continue;
      if (!(Number(typed) > 0)) return notice(`Write the ${side} as a number, like 62 or 62.5.`);
      sides[side] = { mm: Number(typed) * 10, off: 1 };
    }
    if (!Object.keys(sides).length) return notice("Write at least one size.");
    if (await attempt(() => call("/api/fit/keep", { name: $("fit-typed").value, sides }))) {
      event.target.reset();
      reload();
    }
  };

  // ---- the list for the insurance -----------------------------------------------------------------------------

  const change = (entry, what) => attempt(() => call("/api/insurance/change", { name: entry.name, room: entry.room, ...what })).then(countUp);
  function goods(entry) {
    const id = "goods-" + (goods.many = (goods.many || 0) + 1);
    const on = el("input", { type: "checkbox", id, onchange: () => { on.closest(".goods").item.on = on.checked; change(entry, { on: on.checked }); } });
    const value = el("input", { type: "text", inputMode: "decimal", autocomplete: "off", "aria-label": `Value of ${entry.shown} in euros`, onchange: () => {
      const typed = value.value.replace(/[€\s]/g, "").replace(/\.(?=\d{3}(\D|$))/g, "").replace(",", ".");
      if (typed && !(Number(typed) >= 0)) return notice("Write the value as a number, like 250.");
      value.closest(".goods").item.value = typed ? Number(typed) : null;
      change(entry, { value: typed ? Number(typed) : null });
    } });
    const note = el("input", { type: "text", className: "remark", maxLength: 300, autocomplete: "off", placeholder: "Note, such as a serial number", "aria-label": `Note about ${entry.shown}`, onchange: () => change(entry, { note: note.value }) });
    const node = el("div", { className: "goods" }, el("label", { htmlFor: id }, on, " ", el("span")), value, el("span", { className: "hint" }), note);
    node.show = (e) => {
      setText(node.querySelector("span"), e.count > 1 ? `${e.count} × ${e.shown}` : e.shown);
      setText(node.querySelector(".hint"), [e.where, e.private && "Private", e.guess && "I'm not sure what it is", e.receipt && (e.price ? `Receipt: ${e.receipt}` : e.receipt)].filter(Boolean).join(". "));
      on.checked = e.on;
      value.placeholder = e.price ? `€${e.price}` : "Value €";
      if (document.activeElement !== value) value.value = e.value ?? "";
      if (document.activeElement !== note) note.value = e.note;
    };
    return node;
  }
  function countUp() {
    const chosen = [...document.querySelectorAll(".goods")].map((node) => node.item).filter((e) => e.on);
    const total = chosen.reduce((sum, e) => sum + (e.value ?? e.price ?? 0), 0);
    setText($("insurance-count"), `Choose what goes in: ${count(chosen.length, "thing")}${total ? `, €${total.toLocaleString("en")}` : ""}`);
  }
  let waiting = null;
  const list = part("insurance", async () => {
    clearTimeout(waiting);
    const state = await call("/api/insurance");
    if (!state.ready) throw new Error("not here");
    $("insurance-go").disabled = state.busy;
    $("insurance-open").hidden = state.busy || !state.made;
    setText($("insurance-said"), state.busy ? `Working on it, ${state.step[0]} of ${state.step[1]}` : state.trouble || (state.made ? `Made ${state.made.when}, with ${count(state.made.count, "thing")}.` : state.faces ? "" : "I can't look for faces to hide in this mode, so the list has no pictures."));
    if (state.busy) waiting = setTimeout(list, 1000);
    if (!state.entries) return;
    const rooms = Object.entries(state.entries.reduce((all, e) => ({ ...all, [e.room]: [...(all[e.room] || []), e] }), {}));
    keyed($("insurance-rooms"), rooms, ([room]) => room, ([room]) => el("div", {}, el("h3", {}, sentence(room)), el("div")),
      (node, [, entries]) => keyed(node.lastChild, entries, (e) => e.name, goods, (row, e) => row.show(e)));
    countUp();
  });
  $("insurance-go").onclick = async () => { await attempt(() => call("/api/insurance/make", {})); list(); };
}
