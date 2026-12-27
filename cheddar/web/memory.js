"use strict";
let memory = null;     // the last answer of /api/memory
let thing = null;      // the thing in the detail view, from /api/thing
let ghost = false;
let doubts = [];       // things whose name I'm not sure of
let picked = null;     // a Set of ids while selecting several

const TABS = ["things", "unsure", "taught", "later", "drawers", "ignored", "you"];
const where = () => {
  const [, tab, value] = location.hash.match(/^#(\w+)(?:=(.*))?$/) || [];
  return { tab: tab || "things", value: decodeURIComponent(value || "") };
};

// ---- loading and moving around -------------------------------------------------------

async function load() {
  const [state, answer, unsure] = await Promise.all([call("/api/state?after=999999999"), call("/api/memory"), call("/api/doubts")]);
  ghost = state.ghost;
  doubts = unsure.doubts;
  memory = answer;
}

/** Fetch again and show it, after something changed. */
async function reload() {
  try {
    await load();
    await show();
  } catch (error) {
    notice(error.message);
  }
}

async function show() {
  const { tab, value } = where();
  $("loading").hidden = true;
  $("ghost-note").hidden = !ghost;
  [...$("tabs").children].forEach((link) => {
    const name = link.hash.slice(1), here = name === tab || name === "things" && !TABS.includes(tab);
    if (here) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
    if (name === "unsure") setText(link, "Not sure" + (doubts.length ? ` (${doubts.length})` : ""));
    if (name === "later") setText(link, "To name later" + (memory.captures.length ? ` (${memory.captures.length})` : ""));
  });
  if (tab === "thing") thing = await call("/api/thing?id=" + encodeURIComponent(value));
  const view = tab === "thing" ? "thing" : TABS.includes(tab) ? tab : "things";
  for (const name of [...TABS, "thing"]) $(name + "-view").hidden = name !== view;
  ({ things: showThings, unsure: showUnsure, thing: showThing, taught: showTaught, later: showLater, drawers: showDrawers, ignored: showIgnored, you: showYou })[view]();
}

async function go() {
  const { tab, value } = where();
  if (tab === "same") {        // from "I have 4 things called necklace"
    $("search").value = value;
    $("room").value = "";
    picked = new Set(memory.things.filter((t) => t.name === value).map((t) => t.id));
  } else if (tab !== "things") picked = null;
  try {
    await show();
    window.scrollTo(0, 0);
    if (tab === "thing") $("thing-name").focus({ preventScroll: true });
  } catch (error) {
    notice(error.message);
    location.replace("#things");
  }
}
window.onhashchange = () => { if (memory) go(); };

/** Look for news, unless that would move something the user is about to use. */
async function poll() {
  if (document.hidden || !memory || busy()) return;
  const { tab } = where();
  if (tab === "thing" || picked || $("groups").matches(":hover")) return;
  try {
    await load();
    if (!busy() && where().tab === tab) await show();
  } catch { /* the next try may work */ }
}

// ---- things -----------------------------------------------------------------------------

/** [[heading, items]], in order of category, what has none last. A thing called "vape" goes with the vapes. */
function grouped(items) {
  const groups = new Map();
  for (const item of items) {
    const category = item.category || memory.categories.find((c) => c === item.name) || (item.furniture ? "\uffffFurniture" : "\ufffeEverything else");
    groups.set(category, [...(groups.get(category) || []), item]);
  }
  return [...groups].sort(([a], [b]) => (a < b ? -1 : 1)).map(([name, list]) => [sentence(name.replace(/^[\ufffe\uffff]/, "")), list]);
}

const lastPlace = (t) => (t.told ? "Not seen yet"
  : `${t.visible ? "" : "Last seen "}${t.place}${memory.rooms.length > 1 ? ` in the ${t.room}` : ""}${t.visible ? " right now" : ", " + t.when}`);

function showThings() {
  const words = $("search").value.trim().toLowerCase(), room = $("room").value;
  keyed($("room"), ["", ...memory.rooms], (r) => r, (r) => el("option", { value: r }, r ? sentence(r) : "All rooms"));
  $("room").value = room;
  $("room").hidden = memory.rooms.length < 2;
  const only = where().tab === "same" && same(words, where().value);
  const found = memory.things.filter((t) => (!room || t.room === room)
    && (only ? same(t.name, words) : [t.name, t.category, t.place, t.room, t.label].some((v) => v.toLowerCase().includes(words))));
  found.sort((a, b) => a.name.localeCompare(b.name) || b.visible - a.visible || a.id - b.id);
  keyed($("groups"), grouped(found), ([name]) => name, ([name]) => el("section", {}, el("h2", {}, name), el("ul", { className: "cards" })),
    (node, [, list]) => keyed(node.lastChild, list, (t) => t.id, makeCard, fillCard));
  $("no-things").hidden = found.length > 0;
  setText($("no-things"), memory.things.length ? "Nothing like that. Try another word or room."
    : "Nothing yet. Things show up here once a camera has seen them for a few seconds.");
  showPicking();
}

function makeCard() {
  const link = el("a", {}, el("span", { className: "thumb" }), el("strong"), el("span"), el("span", { className: "hint" }));
  const more = button("\u22ef", null, { className: "more" }), tick = el("input", { type: "checkbox" });
  const node = el("li", { className: "card" }, link, more, tick);
  const pick = () => {
    const id = node.item.id;
    if (!picked.delete(id)) picked.add(id);
    fillCard(node, node.item);
    showPicking();
  };
  link.onclick = (event) => { if (picked) { event.preventDefault(); pick(); } };
  tick.onchange = pick;
  withMenu(node, more, () => [node.item.name, thingItems(node.item, { changed: reload, better: true,
    example: ghost ? null : () => moreExamples(node.item) })]);
  return node;
}

function fillCard(node, t) {
  const [link, more, tick] = node.children, [thumb, name, place, pictures] = link.children;
  link.href = "#thing=" + t.id;
  if (t.snapshot) {
    if (!thumb.firstElementChild) thumb.replaceChildren(el("img", { alt: "", loading: "lazy", draggable: false }));
    setSource(thumb.firstElementChild, picturePath(t.snapshot, "crop"));
  } else setText(thumb, "No picture");
  thumb.classList.toggle("none", !t.snapshot);
  setText(name, t.name);
  setText(place, sentence(lastPlace(t)));
  setText(pictures, [count(t.pictures, "picture"), t.examples && count(t.examples, "example"), t.important && "reminder on", t.private && "private"]
    .filter(Boolean).join(", "));
  more.setAttribute("aria-label", `Change ${t.name}`);
  more.hidden = Boolean(picked);
  tick.hidden = !picked;
  tick.checked = Boolean(picked && picked.has(t.id));
  tick.setAttribute("aria-label", `Select ${t.name}, ${lastPlace(t)}`);
  node.classList.toggle("picked", tick.checked);
}

function showPicking() {
  $("select").setAttribute("aria-pressed", Boolean(picked));
  setText($("select"), picked ? "Stop selecting" : "Select several");
  $("picking").hidden = !picked;
  if (!picked) return;
  setText($("picked-count"), picked.size ? `${picked.size} selected` : "Click the things you mean");
  $("join").disabled = picked.size < 2;
  $("forget-picked").disabled = !picked.size;
}

function stopPicking() {
  picked = null;
  if (where().tab === "same") location.replace("#things");
}

$("search").oninput = () => {
  if (where().tab === "same") history.replaceState(null, "", "#things");
  showThings();
};
$("room").onchange = showThings;
$("select").onclick = () => {
  if (picked) stopPicking();
  else picked = new Set();
  showThings();
};
const chosen = () => memory.things.filter((t) => picked.has(t.id));

$("join").onclick = async () => {
  const things = chosen();  // newest first, as the server sends them
  let keep = things[0].id;
  const choices = things.map((t) => el("label", { className: "keep" },
    el("input", { type: "radio", name: "keep", checked: t.id === keep, onchange: () => { keep = t.id; } }),
    t.snapshot && el("img", { src: picturePath(t.snapshot, "crop"), alt: "" }),
    el("span", {}, el("strong", {}, t.name), el("span", { className: "hint" }, lastPlace(t)))));
  const one = el("input", { type: "checkbox", checked: true });
  const done = await openDialog({ title: `Make these ${things.length} one thing`, submit: "Join them", body: [
    el("p", {}, "Which one should I keep? It gets the pictures and history of the others. This can't be undone."),
    el("div", { className: "keeps", role: "radiogroup", "aria-label": "Which one to keep" }, choices),
    el("label", { className: "switch" }, one, el("span", {}, "I only have one of these"))],
    run: async () => {
      const others = things.map((t) => t.id).filter((id) => id !== keep);
      notice((await call("/api/merge", { keep, others, one: one.checked })).text);
    } });
  if (!done) return;
  stopPicking();
  reload();
};

$("forget-picked").onclick = async () => {
  const things = chosen();
  const done = await confirmFirst(`Forget ${count(things.length, "thing")}?`,
    `${things.map((t) => t.name).join(", ")}. Their history and pictures are deleted.`, "Forget them", async () => {
      for (const t of things) await call("/api/forget", { id: t.id });
      notice(`Okay, I've forgotten ${count(things.length, "thing")}.`);
    });
  if (done) stopPicking();
  reload();
};

// ---- one thing ------------------------------------------------------------------------------

const picturePlace = (p) => [p.when, p.place].filter(Boolean).join(", ");
const advice = (n) => (n === 0 ? "No example yet. Teach me one, and I can tell it apart from things like it."
  : n < 3 ? "2 or 3 more from other angles help me recognise it." : "That's plenty to recognise it by. More from new angles never hurt.");

function showThing() {
  const t = thing;
  $("thing-picture").replaceChildren(t.snapshot ? el("img", { src: picturePath(t.snapshot, "crop"), alt: `Picture of ${t.name}` })
    : el("span", { className: "thumb none" }, "No picture"));
  setText($("thing-name"), sentence(t.name));
  setText($("thing-where"), t.told ? "You told me about it. I haven't seen it yet." : sentence(lastPlace(t)) + `. First seen ${t.since}.`);
  setText($("thing-kind"), (t.one ? "One particular thing" : `Any ${t.name}`) + (t.category ? `. Category: ${t.category}` : "") + ".");
  const twins = memory.things.filter((o) => o.name === t.name && !o.furniture).length - 1;
  $("thing-twins").hidden = twins < 1;
  const [words, link] = $("thing-twins").children;
  setText(words, twins === 1 ? `There is another ${t.name}.` : `There are ${twins} others called ${t.name}.`);
  setText(link, "Are they the same one?");
  link.href = "#same=" + encodeURIComponent(t.name);
  $("thing-remind").checked = t.important;
  $("thing-remind-row").hidden = t.furniture;
  $("thing-private").checked = t.private;
  $("thing-dismiss").hidden = t.told;
  $("no-pictures").hidden = t.pictures.length > 0;
  keyed($("pictures"), t.pictures, (p) => p.file, (p) => {
    const look = el("button", { type: "button" }, el("img", { src: picturePath(p.file), alt: `${t.name}, ${picturePlace(p)}`, loading: "lazy" }));
    const more = button("\u22ef", null, { className: "more", "aria-label": `Choices for the picture from ${p.when}` });
    const node = el("li", {}, look, el("div", {}, el("span", {}, p.place || "Taken for you"), el("span", { className: "hint" })), more);
    look.onclick = () => lookAt(node.item);
    withMenu(node, more, () => ["This picture", [
      { text: "See it large", run: () => lookAt(node.item) },
      !ghost && { text: "Use this picture for training", run: () => trainFrom(node.item) },
      { text: "Delete this picture", danger: true, run: () => deletePicture(node.item) }]]);
    return node;
  }, (node, p) => setText(node.children[1].lastChild, p.when));
  setText($("thing-advice"), advice(t.examples.length));
  showExamples($("thing-examples"), t.examples, t.name);
  $("history").replaceChildren(...t.history.map((h) => el("li", {}, el("strong", {}, h.what),
    [h.place && (h.what === "Disappeared" ? ", last seen " : " ") + h.place, h.room && memory.rooms.length > 1 && ` in the ${h.room}`, h.who && `, with ${h.who} next to it`].filter(Boolean).join(""),
    el("span", { className: "hint" }, " " + h.when))));
  if (!t.history.length) $("history").append(el("li", { className: "hint" }, "Nothing has happened to it since I first saw it."));
}

async function lookAt(p) {
  let next = null;
  const choose = (work) => (event) => { next = work; event.target.closest("dialog").close(); };
  await viewPicture(picturePath(p.file), `${sentence(thing.name)}, ${picturePlace(p)}`, [el("div", { className: "row" },
    !ghost && button("Use this picture for training", choose(trainFrom)), button("Delete this picture", choose(deletePicture), { className: "danger" }))]);
  if (next) next(p);
}

async function trainFrom(p) {
  if (await teachDialog(memory, { title: "Draw a box around the thing", sources: [{ label: p.when, file: p.file, box: p.box }],
    name: thing.name, category: thing.category })) reload();
}
async function deletePicture(p) {
  if (await attempt(() => call("/api/picture/remove", { file: p.file }))) reload();
}

/** Choose from every picture of things with this name, or take one now. */
async function moreExamples({ name, category }) {
  const cameras = memory.cameras.map((camera) => ({ label: `${sentence(camera)}, now`, camera }));
  try {
    const known = await Promise.all(memory.things.filter((t) => t.name === name).slice(0, 5).map((t) => call("/api/thing?id=" + t.id)));
    const pictures = known.flatMap((t) => t.pictures.map((p) => ({ label: p.when, file: p.file, box: p.box })));
    if (await teachDialog(memory, { title: `Teach another example of ${name}`, sources: [...pictures, ...cameras], name, category })) reload();
  } catch (error) {
    notice(error.message);
  }
}

$("thing-edit").onclick = async () => {
  try {
    if (await editThing(thing, { image: cropImage(thing), better: true })) reload();
  } catch (error) {
    notice(error.message);
  }
};
$("thing-teach").onclick = () => moreExamples(thing);
$("thing-dismiss").onclick = async () => { if (await attempt(() => call("/api/dismiss", { id: thing.id }))) { await load(); location.hash = "#things"; } };
$("thing-forget").onclick = async () => { if (await forgetThing(thing)) { await load(); location.hash = "#things"; } };
$("thing-remind").onchange = async () => { await attempt(() => call("/api/remind", { id: thing.id, on: $("thing-remind").checked })); reload(); };
$("thing-private").onchange = async () => {
  await attempt(() => call("/api/describe", { name: thing.name, one: thing.one, private: $("thing-private").checked }));
  reload();
};

// ---- taught names -------------------------------------------------------------------------------

function showExamples(list, examples, name) {
  keyed(list, examples, (e) => e.id, (e) => {
    const more = el("button", { type: "button", "aria-label": `Example from ${e.when}` }, thumbnail(e.picture, e.box));
    const node = el("li", {}, more);
    withMenu(node, more, () => [`Example of ${name}`, [
      e.picture && { text: "See the whole picture", run: () => viewPicture(picturePath(e.picture, "clean"), `${sentence(name)}, ${e.when}`) },
      { text: "Move to another name", run: () => moveExample(e, name) },
      { text: "Remove", danger: true, run: async () => { if (await attempt(() => call("/api/example/remove", { id: e.id }))) reload(); } }]]);
    return node;
  });
}

async function moveExample(example, name) {
  const input = el("input", { id: "move-to", maxLength: 60, required: true, autocomplete: "off", list: "move-names" });
  const names = memory.taught.map((t) => t.name).filter((n) => n !== name);
  const done = await openDialog({ title: `This is not ${name}`, submit: "Move it", body: [
    el("div", { className: "preview" }, thumbnail(example.picture, example.box)),
    el("div", { className: "fields" }, el("label", { htmlFor: "move-to" }, "It is"), input,
      el("datalist", { id: "move-names" }, names.map((value) => el("option", { value }))))],
    run: async () => {
      await call("/api/example/move", { id: example.id, name: input.value.trim() });
      notice(`Moved to ${input.value.trim()}.`);
    } });
  if (done) reload();
}

function showTaught() {
  keyed($("names"), grouped(memory.taught), ([name]) => name, ([name]) => el("section", {}, el("h2", {}, name), el("div")),
    (node, [, list]) => keyed(node.lastChild, list, (t) => t.name, (t) => {
      const item = () => entry.item;
      const entry = el("article", { className: "taught" },
        el("div", { className: "row" }, el("h3", {}, t.name), el("span", { className: "hint" }),
          button("Teach another example", () => moreExamples(item())), button("Edit", () => editName(item())),
          button("Forget", () => forgetName(item()), { className: "danger" })),
        el("ul", { className: "examples" }), el("p", { className: "hint" }));
      return entry;
    }, (entry, t) => {
      setText(entry.firstChild.children[1], [t.one ? "one particular thing" : "any of this sort", t.private && "private"].filter(Boolean).join(", "));
      showExamples(entry.children[1], t.examples, t.name);
      setText(entry.lastChild, t.examples.length < 3 ? advice(t.examples.length) : "");
    }));
  $("no-names").hidden = memory.taught.length > 0;
  $("borrowed-box").hidden = !memory.borrowed.length;
  keyed($("borrowed"), memory.borrowed, (t) => t.name, (t) => {
    const node = el("article", { className: "taught" }, el("div", { className: "row" }, el("h3", {}, t.name), el("span", { className: "hint" }),
      button("Edit", () => editName({ ...node.item, private: false, examples: [] })), button("Forget", () => forgetName({ ...node.item, examples: [] }), { className: "danger" })),
    el("ul", { className: "examples" }));
    return node;
  }, (node, t) => {
    setText(node.firstChild.children[1], `from ${t.from}, ${count(t.looks, "picture")}`);
    keyed(node.lastChild, t.pictures.slice(0, 12), (file) => file, (file) => el("li", {}, thumbnail(file, null, `Picture of ${t.name}`)));
  });
}

// ---- what gets mixed up --------------------------------------------------------------------------

$("check").onclick = async () => {
  $("check").disabled = true;
  try {
    const { names } = await call("/api/mixups");
    const face = (name, file) => el("span", { className: "face" }, file ? el("img", { src: picturePath(file, "clean"), alt: "" }) : null, el("span", {}, name));
    const pairs = [], done = new Set();
    for (const n of names) {
      for (const other of n.mixed) {
        const pair = [n.name, other.name].sort().join("\n");
        if (!done.has(pair)) pairs.push([n, other]);
        done.add(pair);
      }
    }
    const weak = names.filter((n) => n.looks > 1 && n.missed), few = names.filter((n) => n.looks < 3);
    $("mixups").replaceChildren(
      el("p", {}, !names.length ? "Nothing taught yet." : pairs.length ? "These look alike to me. More pictures of each, from more sides, help me tell them apart."
        : "No two names look alike to me."),
      el("ul", { className: "pairs" }, pairs.map(([a, b]) => el("li", {}, face(a.name, a.picture), el("span", { className: "hint" }, "and"), face(b.name, b.picture),
        [a.name, b.name].map((name) => memory.taught.some((t) => t.name === name) && button(`Teach ${name}`, () => moreExamples(memory.taught.find((t) => t.name === name)), { className: "small" }))))),
      ...weak.map((n) => el("p", { className: "hint" }, `${sentence(n.name)}: I would miss ${n.missed} of its ${n.looks} pictures if I hadn't learned that exact one. Pictures from more sides help.`)),
      few.length ? el("p", { className: "hint" }, `Fewer than 3 pictures: ${few.map((n) => n.name).join(", ")}.`) : "");
  } catch (error) {
    notice(error.message);
  }
  $("check").disabled = false;
};

// ---- not sure --------------------------------------------------------------------------------------

function showUnsure() {
  $("no-unsure").hidden = doubts.length > 0;
  keyed($("unsure"), doubts, (d) => d.id + d.guess + d.other, (d) => {
    const settle = (name) => async () => {
      if (await attempt(() => call("/api/doubt", name ? { id: d.id, name } : { id: d.id }))) reload();
    };
    const names = [...new Set([d.guess, d.other, d.name].filter(Boolean))];
    return el("li", { className: "card" }, el("span", { className: "thumb" }, el("img", { src: picturePath(d.snapshot, "crop"), alt: "", loading: "lazy" })),
      el("strong", {}, d.guess === d.name ? `Is “${d.guess}” the right word?` : `Is this ${/^\S+('s|s')\s/.test(d.guess) ? "" : "the "}${d.guess}?`), el("span", { className: "hint" }, sentence(lastPlace(d))),
      el("div", { className: "row" }, names.map((name) => button(name === d.guess ? `Yes, ${name}` : `No, ${name}`, settle(name))),
        button("Something else", async () => {
          try {
            if (await editThing(d, { image: cropImage(d) })) reload();
          } catch (error) { notice(error.message); }
        }), button("Skip", settle(null))));
  });
}

async function editName(t) {
  const fields = nameFields(memory, { name: t.name, category: t.category, one: t.one });
  const secret = el("input", { type: "checkbox", checked: t.private });
  const done = await openDialog({ title: `Edit ${t.name}`, body: [fields.element,
    el("label", { className: "switch" }, secret, el("span", {}, "Private: never tell friends' Cheddars about it"))],
    run: async () => {
      const { name, one, category } = fields.read();
      const now = same(name, t.name) ? t.name : (await call("/api/rename", { old: t.name, name })).name;
      await call("/api/describe", { name: now, one, category, private: secret.checked });
      notice(same(name, t.name) ? "Saved." : renamedWords(t.name, now));
    } });
  if (done) reload();
}

async function forgetName(t) {
  if (await confirmFirst(`Forget how to recognise ${t.name}?`, `${t.examples.length ? sentence(count(t.examples.length, "example is", "examples are")) + " deleted. " : ""}Things I have already seen stay in the list.`,
    "Forget it", () => call("/api/unlearn", { name: t.name }))) reload();
}

// ---- to name later ----------------------------------------------------------------------------------

function showLater() {
  $("no-batches").hidden = memory.captures.length > 0;
  keyed($("batches"), memory.captures, (b) => b.batch, makeBatch, (node, batch) => {
    setText(node.querySelector("h2"), `${count(batch.shots.length, "picture")} from the ${[...new Set(batch.shots.map((s) => s.room))].join(" and the ")}, ${batch.when}`);
    keyed(node.querySelector(".shots"), batch.shots, (s) => s.id, makeShot);
  });
}

function makeShot(shot) {
  const frame = el("div", { className: "drawing" }, el("img", { src: picturePath(shot.file, "clean"), alt: "Picture to draw on", draggable: false }));
  const words = el("span", { className: "hint" });
  const clear = button("Skip this one", () => { node.draw.set(null); say(); });
  const say = () => {
    setText(words, (memory.rooms.length > 1 ? sentence(shot.room) + ". " : "") + (node.draw.box ? "" : "Will be skipped. Drag a box to use it."));
    clear.hidden = !node.draw.box;
  };
  const node = el("li", {}, frame, el("div", { className: "row" }, words, clear, button("Delete", async () => {
    if (await attempt(() => call("/api/capture/remove", { id: shot.id }))) reload();
  }, { className: "danger" })));
  node.draw = drawable(frame, { ondone: say });
  node.draw.set(shot.box);
  say();
  return node;
}

function makeBatch(batch) {
  const fields = nameFields(memory, { name: batch.note }), shots = el("ul", { className: "shots" });
  const problem = el("p", { className: "problem", role: "alert" });
  const save = el("button", { type: "submit" }, "Save");
  const form = el("form", { className: "batch" }, el("h2"), shots, fields.element, problem,
    el("div", { className: "row" }, save, button("Delete these pictures", async () => {
      if (await confirmFirst("Delete these pictures?", "They have no name yet, so nothing else is lost.", "Delete them",
        () => call("/api/capture/remove", { batch: batch.batch }))) reload();
    }, { className: "danger" })));
  form.onsubmit = async (event) => {
    event.preventDefault();
    if (save.disabled) return;
    const drawn = [...shots.children].filter((node) => node.draw.box);
    problem.textContent = drawn.length ? "" : "Drag a box around the thing in at least one picture.";
    if (!drawn.length) return;
    save.disabled = true;
    let answer = null;
    try {
      for (const node of drawn) {
        answer = await call("/api/teach", { file: node.item.file, box: node.draw.box, ...fields.read() });
        await call("/api/capture/remove", { id: node.item.id }); // so that trying again never teaches it twice
      }
      await call("/api/capture/remove", { batch: batch.batch });
      notice(answer.text);
    } catch (error) {
      problem.textContent = error.message;
    }
    save.disabled = false;
    reload();
  };
  return form;
}

// ---- drawers and boxes ---------------------------------------------------------------------------------

function showDrawers() {
  $("places").replaceChildren(...memory.stashes.map((s) => el("option", { value: s.place })));
  $("no-stashes").hidden = memory.stashes.length > 0;
  keyed($("stashes"), memory.stashes, (s) => s.id, (s) => el("section", {}, el("h2", {}, sentence(s.place)), el("ul", { className: "stash" })),
    (node, s) => keyed(node.lastChild, s.items, (i) => i.id, () => {
      const take = (all) => async () => {
        const { id, quantity } = item.item;
        if (await attempt(() => call("/api/stash/take", { id, quantity: all ? quantity : 1 }))) reload();
      };
      const item = el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), button("Take one", take(false)), button("Take all", take(true)));
      return item;
    }, (node, i) => {
      const [words, one, all] = node.children;
      setText(words.firstChild, i.name + (i.description ? ` (${i.description})` : ""));
      setText(words.lastChild, `${i.quantity === 1 ? "One" : i.quantity} there. You told me ${i.when}`);
      one.setAttribute("aria-label", `Take one ${i.name}`);
      all.setAttribute("aria-label", `Take all ${i.name}`);
      one.hidden = i.quantity < 2;
      setText(all, i.quantity < 2 ? "Take it" : "Take all");
    }));
}

$("stash").onsubmit = async (event) => {
  event.preventDefault();
  const saved = await attempt(() => call("/api/stash/add", { place: $("stash-place").value, name: $("stash-name").value,
    quantity: Number($("stash-quantity").value), description: $("stash-description").value }));
  if (!saved) return;
  $("stash-name").value = $("stash-description").value = "";
  $("stash-quantity").value = 1;
  $("stash-name").focus();
  reload();
};

// ---- what you told me about yourself ------------------------------------------------------------------------

function showYou() {
  $("no-you").hidden = memory.facts.length > 0;
  keyed($("you"), memory.facts, (f) => f.id, (f) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
    button("Forget", async () => { if (await attempt(() => call("/api/fact/remove", { id: f.id }))) reload(); }, { className: "danger", "aria-label": `Forget: ${f.words}` })), (node, f) => {
    setText(node.firstChild.firstChild, f.words);
    setText(node.firstChild.lastChild, `You told me ${f.when}`);
  });
}

// ---- ignored ----------------------------------------------------------------------------------------------

function showIgnored() {
  $("no-ignored").hidden = memory.ignored.length > 0;
  keyed($("ignored"), memory.ignored, (e) => e.id, (e) => el("li", {}, thumbnail(e.picture, e.box, `Something I ignore since ${e.when}`), el("span", { className: "hint" }),
    button("Undo", async () => {
      if (await attempt(() => call("/api/example/remove", { id: e.id }))) { notice("Okay, I'll notice it again."); reload(); }
    }, { className: "small" })), (node, e) => setText(node.children[1], e.when));
}

load().then(go, (error) => setText($("loading"), error.message));
setInterval(poll, 5000);
