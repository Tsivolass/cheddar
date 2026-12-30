"use strict";
// Used by every page. Names can come from other people's computers, so text is only ever added as text.
const $ = (id) => document.getElementById(id);
const post = (path, body, headers = {}) => fetch(path, { method: "POST", body, headers: { "X-Cheddar": "1", ...headers } });

/** Ask for something, or change it when there is data. Throws an Error with a sentence to show. */
async function call(path, data) {
  let response, answer;
  try {
    response = await (data === undefined ? fetch(path) : post(path, JSON.stringify(data)));
  } catch {
    throw Object.assign(new Error("I can't reach Cheddar. Is it still running?"), { offline: true });
  }
  try {
    answer = await response.json();
  } catch {
    throw new Error("Cheddar gave an answer I can't read. Try again.");
  }
  if (!response.ok) throw new Error(answer.error || "That didn't work.");
  return answer;
}

/** Make an element. Anything that is not a property of the element is set as an attribute. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat().filter((child) => child !== null && child !== undefined && child !== false));
  return node;
}
const button = (text, onclick, props = {}) => el("button", { type: "button", onclick, ...props }, text);

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}
function setSource(image, path) {
  if (image.getAttribute("src") !== path) image.src = path;
}
const picturePath = (file, how) => "/snapshot/" + encodeURIComponent(file) + (how ? "?as=" + how : "");
const same = (a, b) => a.trim().toLowerCase() === b.trim().toLowerCase();
const sentence = (text) => text.charAt(0).toUpperCase() + text.slice(1);
const the = (name) => (/^\S+('s|s')\s/.test(name) ? name : "the " + name);  // "tsiv's mug", but "the blue mug"
const count = (n, word, many = word + "s") => `${n} ${n === 1 ? word : many}`;

/** Make the children of `parent` match `items`, keeping what is already there: nothing reloads or loses focus. */
function keyed(parent, items, keyOf, create, update = () => {}) {
  const old = new Map([...parent.children].map((node) => [node.dataset.key, node]));
  const nodes = items.map((item) => {
    const key = String(keyOf(item)), node = old.get(key) || create(item);
    old.delete(key);
    node.dataset.key = key;
    node.item = item;
    update(node, item);
    return node;
  });
  old.forEach((node) => node.remove());
  nodes.forEach((node, i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] || null);
  });
}

/** A photo or a moment of a video, small enough to send: a JPEG as base64. */
function toJpeg(picture, width, height, most, quality = 0.85) {
  const scale = Math.min(1, most / Math.max(width, height));
  const sheet = el("canvas", { width: Math.round(width * scale), height: Math.round(height * scale) });
  sheet.getContext("2d").drawImage(picture, 0, 0, sheet.width, sheet.height);
  return sheet.toDataURL("image/jpeg", quality).split(",")[1];
}
async function photoFrom(file, most) {
  const address = URL.createObjectURL(file), picture = el("img", { src: address });
  try {
    await picture.decode();
    return toJpeg(picture, picture.naturalWidth, picture.naturalHeight, most);
  } catch {
    throw new Error("I can't read that picture.");
  } finally {
    URL.revokeObjectURL(address);
  }
}

// ---- telling the user something ---------------------------------------------------

let noticeTimer = 0;
function notice(text) {
  const box = $("notice");
  box.textContent = text;
  box.hidden = false;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => { box.hidden = true; }, 9000);
}

/** Do something and say how it went. True if it worked. */
async function attempt(work) {
  try {
    const answer = await work();
    if (answer && answer.text) notice(answer.text);
    return true;
  } catch (error) {
    notice(error.message);
    return false;
  }
}

/** A dialog with a form. `run` does the work; if it throws, the sentence is shown and the dialog stays open.
 *  Resolves to true once `run` has worked, or false if the user backed out. */
function openDialog({ title, body = [], submit = "Save", cancel = "Cancel", danger = false, wide = false, run = () => {} }) {
  return new Promise((resolve) => {
    let worked = false;
    const problem = el("p", { className: "problem", role: "alert" });
    const go = submit && el("button", { type: "submit", className: danger ? "danger" : "" }, submit);
    const heading = el("h2", { id: "dialog-title" }, title);
    const box = el("dialog", { className: wide ? "wide" : "", "aria-labelledby": "dialog-title" });
    const form = el("form", { method: "dialog" }, heading, ...body, problem,
      el("div", { className: "row end" }, button(cancel, () => box.close()), go));
    form.onsubmit = async (event) => {
      event.preventDefault();
      if (go.disabled) return;
      go.disabled = true;
      problem.textContent = "";
      try {
        if (await run() !== "stay") {
          worked = true;
          box.close();
        }
      } catch (error) {
        problem.textContent = error.message;
      }
      go.disabled = false;
    };
    box.onclose = () => { box.remove(); resolve(worked); };
    box.append(form);
    document.body.append(box);
    box.showModal();
  });
}
const confirmFirst = (title, text, submit, run) =>
  openDialog({ title, body: [el("p", {}, text)], submit, danger: true, run });

/** Show a kept picture as large as it fits. */
function viewPicture(src, caption, extra = []) {
  return openDialog({ title: caption, wide: true, submit: null, cancel: "Close",
    body: [el("img", { src, alt: caption, className: "large" }), ...extra] });
}

// ---- menus ----------------------------------------------------------------------------

let menu = null;
/** items: [{text, run, checked}] or {note}. `where` is an element, or {x, y} in the window. */
function openMenu(title, items, where, onclose = () => {}) {
  menu?.close();
  const back = document.activeElement;
  const list = el("div", { className: "menu", role: "menu", "aria-label": title }, el("p", { "aria-hidden": "true" }, title));
  const close = (chosen = false) => {
    if (!menu) return;
    menu = null;
    list.remove();
    document.removeEventListener("pointerdown", outside, true);
    window.removeEventListener("resize", dismiss);
    if (back && back.isConnected) back.focus({ preventScroll: true });
    onclose(chosen);
  };
  const dismiss = () => close();
  const outside = (event) => { if (!list.contains(event.target)) close(); };
  for (const item of items.filter(Boolean)) {
    if (item.note) {
      list.append(el("p", {}, item.note));
      continue;
    }
    const entry = button(item.text, () => { close(true); item.run(); },
      { role: "checked" in item ? "menuitemcheckbox" : "menuitem", tabIndex: -1, className: item.danger ? "danger" : "" });
    if ("checked" in item) entry.setAttribute("aria-checked", item.checked);
    list.append(entry);
  }
  const entries = [...list.querySelectorAll("button")];
  list.onkeydown = (event) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key], at = entries.indexOf(document.activeElement);
    const next = step ? (at + step + entries.length) % entries.length : { Home: 0, End: entries.length - 1 }[event.key];
    if (next !== undefined) entries[next].focus();
    else if (event.key === "Escape" || event.key === "Tab") close();
    else return;
    event.preventDefault();
  };
  document.body.append(list);
  const box = where instanceof Element ? where.getBoundingClientRect() : null;
  const x = box ? box.right - list.offsetWidth : where.x;
  const y = box ? (box.bottom + 4 + list.offsetHeight > innerHeight ? box.top - 4 - list.offsetHeight : box.bottom + 4) : where.y;
  list.style.left = scrollX + Math.max(8, Math.min(x, document.documentElement.clientWidth - list.offsetWidth - 8)) + "px";
  list.style.top = scrollY + Math.max(8, Math.min(y, innerHeight - list.offsetHeight - 8)) + "px";
  menu = { close };
  document.addEventListener("pointerdown", outside, true);
  window.addEventListener("resize", dismiss);
  entries[0]?.focus({ preventScroll: true });
}

/** Something that has a menu: from its button, a right-click, or the menu key. */
function withMenu(node, opener, items) {
  const open = (where) => { const [title, list] = items(); openMenu(title, list, where); };
  opener.setAttribute("aria-haspopup", "menu");
  opener.onclick = () => open(opener);
  node.oncontextmenu = (event) => {
    event.preventDefault();
    open(event.clientX || event.clientY ? { x: event.clientX, y: event.clientY } : opener);
  };
}

const busy = () => Boolean(menu || document.querySelector("dialog[open]"));

// ---- drawing a box on a picture ------------------------------------------------------------

function placeBox(node, box) {
  Object.assign(node.style, { left: box[0] * 100 + "%", top: box[1] * 100 + "%",
    width: (box[2] - box[0]) * 100 + "%", height: (box[3] - box[1]) * 100 + "%" });
}

/** Where on `frame` something happened, as fractions of its width and height. */
function within(frame, event) {
  const area = frame.getBoundingClientRect();
  return [(event.clientX - area.left) / area.width, (event.clientY - area.top) / area.height]
    .map((v) => Math.max(0, Math.min(1, v)));
}

/** Let the user drag a box on `frame`, pull its corners, or move it with the arrow keys. */
function drawable(frame, { accepts = () => true, onstart = () => {}, ondone = () => {} } = {}) {
  let box = null, drag = null;
  const area = el("div", { className: "selection", tabIndex: 0, hidden: true, role: "group",
    "aria-label": "Box around the thing. The arrow keys move it. With Shift, they change its size." },
    ["left top", "right top", "left bottom", "right bottom"].map((corner) => el("i", { "data-corner": corner })));
  frame.append(area);
  const set = (next) => {
    box = next;
    area.hidden = !box;
    if (box) placeBox(area, box);
  };
  frame.addEventListener("pointerdown", (event) => {
    if (event.button || !event.isPrimary || !accepts(event)) return;
    const corner = event.target.dataset.corner;
    drag = { x: event.clientX, y: event.clientY, before: box, moved: false,
      from: corner ? [corner.includes("left") ? box[2] : box[0], corner.includes("top") ? box[3] : box[1]] : within(frame, event) };
  });
  frame.addEventListener("pointermove", (event) => {
    if (!drag || !event.isPrimary) return;
    if (!drag.moved) {
      if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) < 5) return;
      drag.moved = true;
      frame.setPointerCapture(event.pointerId);
      onstart();
    }
    const [x, y] = within(frame, event), [fx, fy] = drag.from;
    set([Math.min(x, fx), Math.min(y, fy), Math.max(x, fx), Math.max(y, fy)]);
  });
  const end = (event) => {
    if (!drag || !event.isPrimary) return;
    const { moved, before } = drag;
    drag = null;
    if (!moved) return;
    if (event.type === "pointercancel" || box[2] - box[0] < 0.015 || box[3] - box[1] < 0.015) set(before);
    ondone(box, event);
  };
  frame.addEventListener("pointerup", end);
  frame.addEventListener("pointercancel", end);
  area.onkeydown = (event) => {
    const by = { ArrowLeft: [-0.01, 0], ArrowRight: [0.01, 0], ArrowUp: [0, -0.01], ArrowDown: [0, 0.01] }[event.key];
    if (!by) return;
    event.preventDefault();
    const [l, t, r, b] = box, [dx, dy] = by;
    const next = event.shiftKey ? [l, t, Math.max(l + 0.02, r + dx), Math.max(t + 0.02, b + dy)] : [l + dx, t + dy, r + dx, b + dy];
    if (next.every((v) => v >= 0 && v <= 1)) set(next);
  };
  return { set, get box() { return box; }, get dragging() { return Boolean(drag); }, focus: () => area.focus() };
}

/** The part of a kept picture inside `box`, with some room around it. */
function thumbnail(file, box, alt = "") {
  if (!file) return el("span", { className: "thumb none" }, "No picture");
  const image = el("img", { alt, loading: "lazy", draggable: false }), holder = el("span", { className: "thumb" }, image);
  image.src = box ? `${picturePath(file, "crop")}&box=${box.join(",")}` : picturePath(file, "clean");
  return holder;
}

// ---- naming things -----------------------------------------------------------------------------

let fieldNumber = 0;
/** Name, "this one or any", and category. `memory` is the answer of /api/memory. */
function nameFields(memory, { name = "", category = "", one = null, onname = () => {} } = {}) {
  const id = "field" + ++fieldNumber;
  const names = [...new Set([...memory.taught.map((t) => t.name), ...memory.things.map((t) => t.name), ...memory.sorts])];
  let chosen = one !== null, sorted = category !== "";
  const nameInput = el("input", { id: id + "n", value: name, maxLength: 60, required: true, autocomplete: "off", list: id + "nl",
    placeholder: "blue mug" });
  const categoryInput = el("input", { id: id + "c", value: category, maxLength: 60, autocomplete: "off", list: id + "cl",
    placeholder: "optional, such as vape" });
  const radio = (value) => el("input", { type: "radio", name: id + "o", value, onchange: () => { chosen = true; } });
  const particular = radio("one"), any = radio("any"), anyText = el("span");
  const suggest = () => {
    const words = nameInput.value.trim(), known = memory.taught.find((t) => same(t.name, words));
    if (!chosen) (known ? known.one : !memory.sorts.some((s) => same(s, words))) ? particular.checked = true : any.checked = true;
    if (!sorted) categoryInput.value = known ? known.category : "";
    anyText.textContent = `Any ${words || "thing of this sort"}`;
    onname(words);
  };
  if (chosen) (one ? particular : any).checked = true;
  nameInput.oninput = suggest;
  categoryInput.oninput = () => { sorted = true; };
  const element = el("div", { className: "fields" },
    el("label", { htmlFor: id + "n" }, "Name"), nameInput,
    el("datalist", { id: id + "nl" }, names.map((value) => el("option", { value }))),
    el("div", { className: "choice", role: "radiogroup", "aria-label": "Is it one particular thing?" },
      el("label", {}, particular, el("span", {}, "This particular one")), el("label", {}, any, anyText)),
    el("label", { htmlFor: id + "c" }, "Category"), categoryInput,
    el("datalist", { id: id + "cl" }, memory.categories.map((value) => el("option", { value }))));
  suggest();
  return {
    element, focus: () => nameInput.focus(),
    read: () => ({ name: nameInput.value.trim(), one: particular.checked, category: categoryInput.value.trim() }),
  };
}

/** Change what something is called. Asks whether Cheddar mixed it up, or the name itself should change. */
async function editThing(thing, { image, better = false } = {}) {
  const memory = await call("/api/memory");
  const taught = memory.taught.find((t) => t.name === thing.name && t.examples.length);
  const mixed = el("input", { type: "radio", name: "why", checked: !better }), renamed = el("input", { type: "radio", name: "why", checked: better });
  const why = el("div", { className: "choice", role: "radiogroup", "aria-label": "Why is the name changing?", hidden: true },
    el("label", {}, mixed, el("span", {}, `You mixed it up. This is not ${the(thing.name)}`)),
    el("label", {}, renamed, el("span", {}, `Same thing, better name. Use it everywhere instead of ${thing.name}`)));
  const fields = nameFields(memory, { name: thing.name, category: thing.category, one: taught ? thing.one : null,
    onname: (name) => { why.hidden = !taught || !name || same(name, thing.name); } });
  return openDialog({ title: `Edit ${thing.name}`, body: [image && el("div", { className: "preview" }, image), fields.element, why],
    run: async () => {
      const { name, one, category } = fields.read();
      if (same(name, thing.name) && !(one && !thing.one)) {
        await call("/api/describe", { name: thing.name, one, category });
        notice("Saved.");
      } else if (taught && renamed.checked && !same(name, thing.name)) {
        const answer = await call("/api/rename", { old: thing.name, name });
        await call("/api/describe", { name: answer.name, one, category, private: thing.private });
        notice(renamedWords(thing.name, answer.name));
      } else {
        notice((await call("/api/correct", { id: thing.id, name, one, category })).text);
      }
    } });
}

// Cheddar treats some spellings as one name, such as "dad's mug" and "father's mug".
const renamedWords = (old, name) => (old === name ? `To me that is the same name, so I kept ${old}.` : `Okay, ${old} is now called ${name}.`);

const cropImage = (thing) => thing.snapshot && el("img", { src: picturePath(thing.snapshot, "crop"), alt: "" });

/** The menu for a thing, wherever it is shown. `changed` is called after something was done to it. */
function thingItems(thing, { changed, image = () => cropImage(thing), example, open = true, better }) {
  const after = async (work) => { if (await work()) await changed(); };
  return [
    { text: "Edit", run: () => after(async () => {
      try { return await editThing(thing, { image: image(), better }); } catch (error) { notice(error.message); }
    }) },
    example && { text: "Add another example", run: example },
    open && { text: "See every picture", run: () => { location.href = "/memory#thing=" + thing.id; } },
    !thing.furniture && { text: "Remind me about it", checked: thing.important, run: () => after(() => attempt(async () => {
      await call("/api/remind", { id: thing.id, on: !thing.important });
      notice(thing.important ? `I won't remind you about ${the(thing.name)}.` : `I'll remind you about ${the(thing.name)} if you leave without it.`);
    })) },
    !thing.told && { text: "Not a thing", run: () => after(() => attempt(() => call("/api/dismiss", { id: thing.id }))) },
    { text: "Forget", danger: true, run: () => after(() => forgetThing(thing)) },
  ];
}

const forgetThing = (thing) => confirmFirst(`Forget ${the(thing.name)}?`,
  "Its history and every picture of it are deleted. What you taught me about the name stays.", "Forget it",
  async () => { notice((await call("/api/forget", { id: thing.id })).text); });

/** Teach from a kept picture or from a camera. sources: [{label, file, box}] or [{label, camera}]. */
async function teachDialog(memory, { title, sources, name = "", category = "", one = null }) {
  let source = null, still = null, saved = 0;
  const image = el("img", { alt: "The picture to draw on", draggable: false });
  const frame = el("div", { className: "drawing" }, image), draw = drawable(frame);
  const fields = nameFields(memory, { name, category, one });
  const progress = el("p", { className: "hint", role: "status" }, "Drag a box around the thing. Pull the corners to adjust it.");
  const strip = el("div", { className: "strip" });
  const pick = async (next) => {
    source = next;
    still = null;
    draw.set(null);
    [...strip.children].forEach((node, i) => node.setAttribute("aria-pressed", sources[i] === next));
    if (!next.camera) {
      image.src = picturePath(next.file, "clean");
      return draw.set(next.box);
    }
    try {
      const live = await call("/api/live?camera=" + encodeURIComponent(next.camera));
      if (source !== next) return;
      still = live.still;
      image.src = "/api/still/" + live.still;
      draw.set((live.boxes.find((b) => same(b.name, fields.read().name)) || {}).box || null);
    } catch (error) {
      progress.textContent = error.message;
    }
  };
  strip.append(...sources.map((s) => el("button", { type: "button", className: "source", onclick: () => pick(s) },
    s.file ? thumbnail(s.file, s.box) : null, el("span", {}, s.label))));
  strip.hidden = sources.length < 2;
  pick(sources[0]);
  await openDialog({ title, wide: true, submit: "Teach", cancel: sources.length > 1 ? "Done" : "Cancel",
    body: [strip, frame, progress, fields.element],
    run: async () => {
      if (!draw.box) throw new Error("Drag a box around the thing first.");
      const answer = await call("/api/teach", { box: draw.box, ...fields.read(), ...(source.file ? { file: source.file } : { still }) });
      saved += 1;
      notice(answer.text);
      if (sources.length < 2) return;
      progress.textContent = `Saved. That makes ${count(answer.examples, "picture")} of ${answer.name}. Pick another picture, or press Done.`;
      draw.set(null);
      return "stay";
    } });
  return saved > 0;
}

/** Teach one thing from all cameras of a room at the same moment. `from`: {still, box, others}, if it was marked in one of them. */
async function anglesDialog({ name = "", category = "", one = null, from = null, camera = null }) {
  let memory;
  try {
    memory = await call("/api/memory");
  } catch (error) {
    notice(error.message);
    return false;
  }
  let saved = 0, looking = false;
  const fields = nameFields(memory, { name, category, one }), list = el("ul", { className: "angles" });
  const progress = el("p", { className: "hint", role: "status" });
  const again = button("New pictures", () => look({ camera }));
  const make = (view) => {
    const tick = el("input", { type: "checkbox", checked: view.sure });
    const words = el("span", {}, view.sure ? "" : view.box ? "Is this it? Tick it if so." : "Drag a box around it if you can see it.");
    const frame = el("div", { className: "drawing" }, el("img", { src: "/api/still/" + view.still, alt: `Picture from the ${view.camera} camera`, draggable: false }));
    const draw = drawable(frame, { ondone: (box) => { tick.checked = Boolean(box); setText(words, ""); } });
    draw.set(view.box);
    return Object.assign(el("li", {}, el("label", { className: "switch" }, tick, el("strong", {}, sentence(view.camera)), words), frame),
      { read: () => tick.checked && { still: view.still, box: draw.box, camera: view.camera } });
  };
  const look = async (request) => {
    if (looking) return;
    looking = again.disabled = true;
    setText(progress, "Looking for it in every picture. This can take some seconds.");
    try {
      const { views } = await call("/api/angles", request);
      list.replaceChildren(...views.map(make));
      setText(progress, "Check the boxes. Only the ticked pictures are learned.");
    } catch (error) {
      setText(progress, error.message);
    }
    looking = again.disabled = false;
  };
  look(from || { camera });
  await openDialog({ title: "Teach from all angles", wide: true, submit: "Teach", cancel: "Done",
    body: [el("p", { className: "hint" }, "Hold the thing where all cameras can see it. Turn it a little, take new pictures, and teach it again: every side helps."),
      list, el("div", { className: "row" }, again, progress), fields.element],
    run: async () => {
      const views = [...list.children].map((node) => node.read()).filter(Boolean);
      if (looking || !views.length) throw new Error("Tick at least one picture.");
      const empty = views.find((v) => !v.box);
      if (empty) throw new Error(`Drag a box around the thing in the picture from ${empty.camera}, or untick it.`);
      const answer = await call("/api/teach", { ...fields.read(), views });
      saved += 1;
      list.replaceChildren();
      setText(progress, `Saved. That makes ${count(answer.examples, "picture")} of ${answer.name}. Turn it and press New pictures, or press Done.`);
      again.focus();
      return "stay";
    } });
  return saved > 0;
}
