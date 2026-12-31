"use strict";
let after = 0, ghost = false;
let state = null;    // the last answer of /api/state
let camera = null;   // the name of the camera on show, or null while all of them are

// ---- conversation -----------------------------------------------------------

function addLine(entry) {
  const mine = entry.text.startsWith("you");
  const item = el("li", { className: mine ? "you" : "" }, entry.text.replace(/^(you|cheddar)( \([^)]*\))?: /, ""));
  if (entry.snapshot) {
    item.append(el("br"), button("Show picture", () => viewPicture(picturePath(entry.snapshot), "Saved picture"), { className: "small" }));
  }
  const log = $("log");
  log.append(item);
  while (log.children.length > 200) log.firstChild.remove();
  log.scrollTop = log.scrollHeight;
}

async function say(text) {
  try {
    await call("/api/say", { text });
  } catch (error) {
    addLine({ text: error.message });
  }
  await refreshing;  // that one may have been asked before this was said
  await refresh();
}

const example = new URLSearchParams(location.search).get("try");       // from the list of features: to look at, change and send
if (example) {
  $("words").value = example.slice(0, 1000);
  $("words").select();
  history.replaceState(null, "", "/");
}

$("ask").onsubmit = (event) => {
  event.preventDefault();
  const words = $("words").value.trim();
  if (!words) return;
  $("words").value = "";
  say(words);
};
$("ghost").onclick = async () => {
  $("ghost").disabled = true;
  await say(ghost ? "ghost mode off" : "ghost mode on");
  $("ghost").disabled = false;
};

// ---- talking to the PC's microphone ----------------------------------------------

let listeningUntil = 0;
$("listen").onclick = () => attempt(async () => {
  const answer = await call("/api/listen", {});
  listeningUntil = Date.now() + answer.seconds * 1000;
  setText($("heard"), "Listening. Just say it, no need for my name.");
  refresh();
});

function showVoice(voice) {
  const listening = Date.now() < listeningUntil;
  $("level").hidden = !voice;
  if (voice) $("level").firstElementChild.style.transform = `scaleX(${Math.max(0, Math.min(1, voice.level || 0))})`;
  $("listen").setAttribute("aria-pressed", listening);
  const heard = voice && voice.heard;
  setText($("heard"), heard ? (voice.addressed === false ? `I heard "${heard}", but not my name.` : `I heard "${heard}".`)
    : listening ? "Listening. Just say it, no need for my name." : "");
}

// ---- what Cheddar knows ---------------------------------------------------------

let refreshing = null;
const refresh = () => (refreshing ||= fetchState().finally(() => { refreshing = null; }));
async function fetchState() {
  try {
    const answer = await call("/api/state?after=" + after);
    for (const entry of answer.lines) {
      after = Math.max(after, entry.n);
      addLine(entry);
    }
    state = answer;
    show();
  } catch (error) {
    setText($("status"), error.message);
  }
}

function show() {
  ghost = state.ghost;
  $("ghost").setAttribute("aria-pressed", ghost);
  $("device").hidden = !state.can_join;
  $("handset").hidden = !/Android|iPhone|iPad/.test(navigator.userAgent);
  setText($("status"), statusWords());
  const { cameras } = state, there = cameras.some((c) => c.name === camera);
  if (cameras.length < 2 && !there) showCamera(cameras.length ? cameras[0].name : null);
  else if (camera && !there) showCamera(null);
  showCameras();
  if (ghost && mode) thaw();
  $("capture").disabled = ghost || !cameras.some(works);
  $("draw").disabled = !canFreeze();
  $("draw").hidden = !camera;
  $("angles").hidden = cameras.length < 2;
  $("angles").disabled = ghost || !cameras.some(works);
  $("later").hidden = !state.captures;
  setText($("later"), `${state.captures} to name`);
  $("unsure").hidden = !state.doubts;
  setText($("unsure"), `${state.doubts} I'm not sure about`);
  setText($("hint"), mode === "draw" ? "Drag a box around the thing. Pull the corners to adjust it."
    : ghost ? "Ghost mode is on, so I'm not watching or saving anything."
    : wall() ? "Choose a camera to see it large, and to teach or change what is in it."
    : canFreeze() ? (matchMedia("(pointer: coarse)").matches ? "Tap something I recognise to change it."
      : "Drag a box around something to teach it to me. Right-click something I recognise to change it.") : "");
  showVoice(state.voice);
  showCall(state.call);
  showTwins();
  showThings();
}

function statusWords() {
  if (ghost) return "Ghost mode: not watching or recording";
  if (state.problem) return "Problem: " + state.problem;
  const { cameras, rooms } = state;
  if (!cameras.length) return "No camera";
  const broken = cameras.filter((c) => !works(c));
  if (broken.length > 1) return `${broken.length} of ${cameras.length} cameras have no picture`;
  if (broken.length) return (cameras.length > 1 ? sentence(broken[0].name) + ": " : "Camera: ") + broken[0].status;
  if (cameras.every((c) => c.dark)) return "Too dark to see much";
  const people = rooms.reduce((sum, r) => sum + r.people, 0);
  return "Watching" + (rooms.length > 1 ? ` ${rooms.length} rooms` : cameras.length > 1 ? ` with ${cameras.length} cameras` : "") + (people === 1 ? ", someone is here" : people ? `, ${people} people here` : "");
}

// ---- the cameras ------------------------------------------------------------------

const works = (c) => c.status === "working";
const wall = () => Boolean(state) && !camera && state.cameras.length > 1;
/** Every camera, room by room. */
const inOrder = () => state.rooms.flatMap((r) => state.cameras.filter((c) => c.room === r.name));

function showCameras() {
  const several = state.cameras.length > 1;
  $("no-cameras").hidden = state.cameras.length > 0;
  $("cameras").hidden = !several;
  $("wall").hidden = !wall();
  $("frame").hidden = !camera;
  if (camera && !$("stream").getAttribute("src")) $("stream").src = "/stream" + cameraQuery();
  keyed($("cameras"), several ? [{ name: null }, ...inOrder()] : [], (c) => c.name ?? "", (c) => button("", () => showCamera(c.name)), (node, c) => {
    node.setAttribute("aria-pressed", c.name === camera);
    setText(node, c.name === null ? "All cameras" : sentence(c.name));
  });
  keyed($("wall"), wall() ? inOrder() : [], (c) => c.name, (c) => {
    const node = el("button", { type: "button", className: "tile", onclick: () => showCamera(c.name) },
      el("img", { alt: "", draggable: false }), el("span", { className: "nothing", hidden: true }), el("span", { className: "caption" }, el("strong"), el("span")));
    keepFresh(node);
    return node;
  }, (node, c) => {
    const [, nothing, caption] = node.children;
    nothing.hidden = works(c) && !ghost;
    setText(nothing, ghost ? "Not watching" : works(c) ? "" : sentence(c.status));
    setText(caption.firstChild, sentence(c.name));
    setText(caption.lastChild, (c.name === c.room ? "" : c.room) + (c.dark && !ghost ? " (dark)" : ""));
    node.setAttribute("aria-label", `Show ${c.name}, in the ${c.room}`);
  });
}

/** Ask for a tile's next picture when the last one has come. A browser allows only six streams at once, so these aren't. */
function keepFresh(node) {
  const next = async () => {
    if (!node.isConnected) return;
    if (document.hidden || ghost || !works(node.item)) return setTimeout(next, 700);
    // Loaded apart and then swapped, so that the tile never goes blank in between.
    const image = el("img", { alt: "", draggable: false, src: `/view?camera=${encodeURIComponent(node.item.name)}&${Date.now()}` });
    try {
      await image.decode();
      node.firstChild.replaceWith(image);
      setTimeout(next, 200);
    } catch {
      setTimeout(next, 1500);
    }
  };
  setTimeout(next);
}

const cameraQuery = () => (camera ? "?camera=" + encodeURIComponent(camera) : "?");
function showCamera(name) {
  if (name === camera) return;
  thaw();
  camera = name;
  if (camera) $("stream").src = "/stream" + cameraQuery();
  else $("stream").removeAttribute("src");  // or it would go on arriving
  $("stream").alt = camera ? `Live picture from the ${camera} camera` : "";
  if (state) show();
}

const seen = (thing) => (thing.told ? "Not seen yet" : thing.visible ? (state.rooms.length > 1 ? `${sentence(thing.room)}, ${thing.place}` : thing.place)
  : `Last seen ${thing.place}${state.rooms.length > 1 ? " in the " + thing.room : ""}, ${thing.when}`);

function showThings(now = false) {
  const list = $("things");
  // Don't move the list under somebody's cursor. The next look comes soon.
  if (!now && (busy() || matchMedia("(hover: hover)").matches && list.matches(":hover"))) return;
  const things = [...state.things].sort((a, b) => b.visible - a.visible || a.name.localeCompare(b.name) || a.id - b.id);
  keyed(list, things, (t) => t.id, () => {
    const image = el("img", { alt: "", draggable: false });
    const look = el("button", { type: "button", className: "look" }, image);
    const more = button("\u22ef", null, { className: "more" });
    const node = el("li", {}, look, el("div", {}, el("strong"), el("span")), more);
    look.onclick = () => viewPicture(picturePath(node.item.snapshot), sentence(node.item.name));
    withMenu(node, more, () => [node.item.name, thingItems(node.item, { changed,
      example: node.item.visible && !ghost && (() => addExample(node.item)) })]);
    return node;
  }, (node, thing) => {
    const [look, words, more] = node.children;
    look.style.visibility = thing.snapshot ? "" : "hidden";
    if (thing.snapshot) setSource(look.firstChild, picturePath(thing.snapshot, "crop"));
    look.setAttribute("aria-label", `Show the picture of ${thing.name}`);
    more.setAttribute("aria-label", `Change ${thing.name}`);
    setText(words.firstChild, thing.name + (thing.important ? " (reminder on)" : ""));
    setText(words.lastChild, seen(thing));
    node.className = !thing.visible && !thing.told ? "gone" : "";
  });
  $("no-things").hidden = things.length > 0;
  setText($("furniture"), state.furniture.length ? "Furniture I use as landmarks: " + state.furniture.join(", ") + "." : "");
}

async function changed() {
  await refresh();
  if (state) showThings(true);
}

// "It thought one necklace was four." Asked once for each number of them.
function showTwins() {
  const left = JSON.parse(localStorage.getItem("different") || "{}");
  const number = (name) => state.things.filter((t) => t.name === name).length;
  // Things that are all in view at the same time are surely not one thing.
  const name = state.twins.find((n) => left[n] !== number(n) && state.things.some((t) => t.name === n && !t.visible));
  $("twins").hidden = !name;
  if (!name) return;
  const [words, link, no] = $("twins").children;
  setText(words, `I have ${number(name)} things called ${name}.`);
  link.href = "/memory#same=" + encodeURIComponent(name);
  no.onclick = () => {
    localStorage.setItem("different", JSON.stringify({ ...left, [name]: number(name) }));
    showTwins();
  };
}

// ---- a call with a friend -------------------------------------------------------------------

let line = "";      // what the buttons are for
function showCall(now) {
  $("call").hidden = !now;
  const talking = now?.state === "talking", sees = Boolean(talking && now.sees);
  $("call-picture").hidden = !sees;
  if (sees && !$("call-picture").getAttribute("src")) $("call-picture").src = "/call.jpg?" + Date.now();
  if (!sees) $("call-picture").removeAttribute("src");
  if (talking && now.board) $("call-picture").hidden = true;
  showBoard(talking && now.board);
  showWords(talking ? now : null);
  if (!now) { line = ""; return; }
  const kind = now.video ? "video call" : "call", time = `${Math.floor(now.seconds / 60)}:${String(now.seconds % 60).padStart(2, "0")}`;
  setText($("call-now"), { ringing: `${now.name} is calling${now.video ? " with video" : ""}`, calling: `Calling ${now.name}`, answering: "Connecting" }[now.state] || `On a ${kind} with ${now.name}, ${time}`);
  const wanted = [now.state, now.muted, now.camera, now.cameras, now.video, now.board, now.draws, sees].join();
  if (line === wanted) return;
  line = wanted;
  const way = (text, does, props) => button(text, async () => { await attempt(() => call("/api/call/do", { way: does })); refresh(); }, props);
  const onBoard = (text, does) => button(text, async () => { await attempt(() => call("/api/call/board", { way: does })); refresh(); });
  $("call-buttons").replaceChildren(...(now.state === "ringing"
    ? [way("Answer", "answer", { className: "go" }), now.video && way("Answer without camera", "answer without camera"), way("Decline", "decline", { className: "danger" })]
    : [talking && way(now.muted ? "Unmute" : "Mute", now.muted ? "unmute" : "mute", { "aria-pressed": now.muted }),
      talking && now.cameras > 0 && way(now.camera ? "Turn my camera off" : "Turn my camera on", now.camera ? "camera off" : "camera on"),
      talking && now.camera && now.cameras > 1 && way("Other camera", "next camera"), ...(!talking || !now.draws ? [] : now.board ? [onBoard("Wipe the lines", "wipe"), onBoard("Back to live", "thaw")]
        : [sees && onBoard("Freeze their picture", "freeze theirs"), now.camera && onBoard("Freeze my picture", "freeze mine")]),
      way("Hang up", "hang up", { className: "danger" })]).filter(Boolean));
}
// What is said, in words: subtitles in the user's language, and notes that the friend agreed to.
let wordsTimer = 0, wordsFor = "";
function showWords(now) {
  const on = Boolean(now?.translating);
  $("call-words").hidden = !on;
  if (on && !wordsTimer) wordsTimer = setInterval(lookAtWords, 400);
  if (!on) { clearInterval(wordsTimer); wordsTimer = 0; $("call-words").replaceChildren(); }
  const told = now && [now.translated && `${now.name} has what you say translated.`, now.their_notes === "on" && `${now.name} is taking notes.`,
    now.notes === "on" && "You are taking notes.", now.notes === "asked" && `Waiting for ${now.name} to say yes to the notes.`].filter(Boolean).join(" ");
  $("call-told").hidden = !told;
  setText($("call-told"), told || "");
  const wanted = now ? [on, now.aloud, now.notes, now.their_notes, now.question, now.translates].join() : "";
  if (wordsFor === wanted) return;
  wordsFor = wanted;
  const way = (text, does, props) => button(text, async () => { await attempt(() => call("/api/call/words", { way: does })); refresh(); }, props);
  $("call-question").hidden = !now?.question;
  setText($("call-question").firstElementChild, now?.question || "");
  $("call-question").lastElementChild.replaceChildren(...(now?.question ? [way("Yes", "yes", { className: "go" }), way("No", "no")] : []));
  $("call-words-buttons").replaceChildren(...(now?.translates ? [way(on ? "Stop translating" : `Translate what ${now.name} says`, on ? "stop translating" : "translate"),
    on && way(now.aloud ? "Only show it" : "Say it too", now.aloud ? "not aloud" : "aloud"),
    now.notes || now.their_notes === "on" ? way("Stop the notes", "stop the notes") : way("Take notes", "take notes")] : []).filter(Boolean));
}
async function lookAtWords() {
  try {
    const { lines, problem } = await call("/api/call/words");
    if (!wordsTimer) return;
    const shown = [...lines.map((l) => ({ key: l.n, text: l.meaning || l.words, hint: l.meaning ? l.words : "" })), ...(problem ? [{ key: "problem", text: "", hint: problem }] : [])];
    keyed($("call-words"), shown, (l) => l.key, () => el("p", {}, el("span"), el("span", { className: "hint" })),
      (node, l) => { setText(node.firstChild, l.text); setText(node.lastChild, l.hint); });
  } catch { /* the next look may work */ }
}
// A picture that stands still, for both to draw on. What the other one draws is fetched a few times a second.
let board = null, boardTimer = 0, stroke = null;
function showBoard(on) {
  $("board").hidden = $("board-hint").hidden = !on;
  if (on && !boardTimer) boardTimer = setInterval(lookAtBoard, 350);
  if (on) lookAtBoard();
  if (!on) { clearInterval(boardTimer); boardTimer = 0; board = stroke = null; $("board-picture").removeAttribute("src"); }
}
async function lookAtBoard() {
  try {
    const { board: now } = await call(`/api/call/board?after=${board ? board.lines.length : 0}&wiped=${board ? board.wiped : ""}`);
    if (!now || !boardTimer) return;
    if (!board || board.id !== now.id) {
      board = { id: now.id, wiped: now.wiped, lines: [] };
      $("board-picture").src = "/board.jpg?id=" + now.id;
      if (now.from) return;      // the lines from the start come with the next look
    }
    if (now.from > board.lines.length) return;
    board.wiped = now.wiped;
    board.lines = [...board.lines.slice(0, now.from), ...now.strokes];
    drawBoard();
  } catch { /* the next look may work */ }
}
function drawBoard() {
  const sheet = $("board-lines"), picture = $("board-picture"), scale = window.devicePixelRatio || 1;
  sheet.width = picture.clientWidth * scale;
  sheet.height = picture.clientHeight * scale;
  const pen = sheet.getContext("2d");
  pen.lineCap = pen.lineJoin = "round";
  for (const { mine, points } of [...(board?.lines || []), ...(stroke ? [{ mine: true, points: stroke }] : [])]) {
    for (const [width, colour] of [[7, "#000a"], [4, mine ? "#ffbe3c" : "#4fd1ff"]]) {     // a dark edge, to be seen on anything
      pen.lineWidth = width * scale;
      pen.strokeStyle = colour;
      pen.beginPath();
      points.forEach(([x, y], i) => pen[i ? "lineTo" : "moveTo"](x * sheet.width, y * sheet.height));
      if (points.length === 1) pen.lineTo(points[0][0] * sheet.width + 0.1, points[0][1] * sheet.height);
      pen.stroke();
    }
  }
}
$("board-picture").onload = window.onresize = drawBoard;
const penAt = (event) => {
  const box = $("board-lines").getBoundingClientRect(), part = (at, from, size) => Math.min(1, Math.max(0, (at - from) / size));
  return [part(event.clientX, box.left, box.width), part(event.clientY, box.top, box.height)].map((v) => Math.round(v * 1e4) / 1e4);
};
$("board-lines").onpointerdown = (event) => {
  if (!board) return;
  event.preventDefault();
  $("board-lines").setPointerCapture(event.pointerId);
  stroke = [penAt(event)];
  drawBoard();
};
$("board-lines").onpointermove = (event) => {
  if (!stroke) return;
  const point = penAt(event), last = stroke.at(-1);
  if (Math.hypot(point[0] - last[0], point[1] - last[1]) < 0.006) return;
  stroke.push(point);
  if (stroke.length === 50) { sendStroke(stroke); stroke = [point]; }
  drawBoard();
};
$("board-lines").onpointerup = $("board-lines").onpointercancel = () => { if (stroke) sendStroke(stroke); stroke = null; };
async function sendStroke(points) {
  try {
    await call("/api/call/board", { way: "draw", id: board.id, points });
  } catch (error) {
    notice(error.message);
  }
  lookAtBoard();
}

$("call-picture").onerror = () => $("call-picture").removeAttribute("src");

setInterval(refresh, 1500);
setInterval(() => { if (Date.now() < listeningUntil) refresh(); }, 300);
refresh();

// Leave room below a tall picture for the name form.
$("stream").onload = () => { $("frame").style.maxWidth = `calc(62vh * ${$("stream").naturalWidth / $("stream").naturalHeight})`; };
// The picture stops for good if the connection drops, so ask for it again.
$("stream").onerror = () => setTimeout(() => { if (camera) $("stream").src = "/stream" + cameraQuery() + "&" + Date.now(); }, 2000);

// ---- pointing at the picture ----------------------------------------------------------
// While somebody decides, the picture stands still, so that a box means what they saw.

let mode = null;      // null, "menu" or "draw"
let frozen = null;    // {still, camera, others, boxes}
let freezing = null;  // the promise of it
let fields = null;    // the name form, while drawing

const canFreeze = () => !ghost && Boolean(state && state.cameras.some((c) => c.name === camera && works(c)));

async function lookNow() {
  return call("/api/live" + cameraQuery());
}
async function standStill(live) {
  frozen = live;
  $("still").src = "/api/still/" + live.still;
  await $("still").decode();
  if (frozen === live) $("still").hidden = false;
}
function thaw() {
  mode = frozen = freezing = fields = null;
  $("still").hidden = $("teach").hidden = true;
  $("actions").hidden = false;
  $("frame").classList.remove("drawing");
  $("marks").replaceChildren();
  drawing.set(null);
}
function showMarks(picked) {
  const landmarks = state.furniture;
  $("marks").replaceChildren(...frozen.boxes.filter((b) => b === picked || !landmarks.includes(b.name)).map((b) => {
    const mark = el("div", { className: "mark" + (b === picked ? " picked" : "") + (b.box[1] < 0.05 ? " top" : "") }, el("span", {}, b.name));
    placeBox(mark, b.box);
    return mark;
  }));
}

/** Cut a box out of the picture that is standing still. */
function cutOut(box) {
  const image = $("still"), w = image.naturalWidth, h = image.naturalHeight;
  const canvas = el("canvas", { width: Math.max(1, (box[2] - box[0]) * w), height: Math.max(1, (box[3] - box[1]) * h) });
  canvas.getContext("2d").drawImage(image, -box[0] * w, -box[1] * h);
  return canvas;
}

const drawing = drawable($("frame"), {
  accepts: (event) => canFreeze() && mode !== "menu" && (mode === "draw" || event.pointerType === "mouse"),
  onstart: () => { if (mode !== "draw") startDrawing(); },
  ondone: (box, event) => {
    if (!box) return thaw();
    if (!fields) return; // still being fetched; startDrawing shows the form
    $("teach").hidden = false;
    if (event.pointerType === "mouse") fields.focus();
  },
});

/** Stand still and let the user draw. With a `box`, the name can be filled in straight away. */
async function startDrawing({ name = "", box = null, first = "name" } = {}) {
  mode = "draw";
  $("notice").hidden = true;
  $("frame").classList.add("drawing");
  $("actions").hidden = true;
  $("marks").replaceChildren();
  if (box) drawing.set(box);
  const mine = freezing = (async () => {
    const [memory] = await Promise.all([call("/api/memory"), frozen || lookNow().then(standStill)]);
    if (mode !== "draw" || freezing !== mine) return;
    fields = nameFields(memory, { name });
    $("teach-fields").replaceChildren(fields.element);
    $("teach-others").hidden = !frozen.others.length;
    show();
    if (!drawing.box || drawing.dragging) return;
    $("teach").hidden = false;
    if (first === "box") drawing.focus();
    else if (!matchMedia("(pointer: coarse)").matches) fields.focus();
  })();
  try {
    await mine;
  } catch (error) {
    notice(error.message);
    thaw();
  }
}
$("draw").onclick = () => startDrawing({ box: [0.4, 0.35, 0.6, 0.65], first: "box" });
$("teach-cancel").onclick = () => { thaw(); show(); };
$("teach").onsubmit = async (event) => {
  event.preventDefault();
  if (!drawing.box || !frozen) return;
  const go = event.submitter;
  if (go) go.disabled = true;
  if (await attempt(() => call("/api/teach", { ...fields.read(), box: drawing.box, still: frozen.still }))) thaw();
  if (go) go.disabled = false;
  changed();
};
$("teach-others").onclick = async () => {
  if (!drawing.box || !frozen) return;
  const from = { still: frozen.still, box: drawing.box, others: frozen.others.map((o) => o.still) };
  if (await anglesDialog({ ...fields.read(), from })) { thaw(); changed(); }
};
$("angles").onclick = async () => {
  if (await anglesDialog({ camera })) changed();
};
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mode === "draw" && !busy()) { thaw(); show(); }
});

async function addExample(thing) {
  try {
    let live = null, found = null;
    for (const c of state.cameras.filter((c) => c.room === thing.room && works(c))) {  // the camera that sees it
      const look = await call("/api/live?camera=" + encodeURIComponent(c.name));
      live ||= look;
      found = look.boxes.find((b) => b.id === thing.id);
      if (found) { live = look; break; }
    }
    if (!live) throw new Error("I need a working camera for that.");
    showCamera(live.camera);
    await standStill(live);
    await startDrawing({ name: thing.name, box: found ? found.box : [0.4, 0.35, 0.6, 0.65] });
    $("frame").scrollIntoView({ block: "nearest" });
  } catch (error) {
    notice(error.message);
    thaw();
  }
}

/** The menu for whatever is at a place in the picture. */
async function pointAt(event, offer) {
  if (mode || menu || !canFreeze()) return;
  mode = "menu";
  const [x, y] = within($("frame"), event), where = { x: event.clientX, y: event.clientY };
  try {
    const live = await lookNow();
    const size = ({ box }) => (box[2] - box[0]) * (box[3] - box[1]);
    const hits = live.boxes.filter(({ box }) => box[0] <= x && x <= box[2] && box[1] <= y && y <= box[3]).sort((a, b) => size(a) - size(b));
    // Furniture has no outline in the live picture, so a click on it only counts when asked for.
    const hit = hits.find((b) => !state.furniture.includes(b.name)) || (offer ? hits[0] : null);
    if (!hit && !offer) return thaw();
    const thing = hit && hit.id && (state.things.find((t) => t.id === hit.id) || await call("/api/thing?id=" + hit.id));
    await standStill(live);
    showMarks(hit);
    const around = [Math.max(0, x - 0.08), Math.max(0, y - 0.1), Math.min(1, x + 0.08), Math.min(1, y + 0.1)];
    const draw = { text: hit ? "Draw a box around something else" : "Draw a box around it", run: () => startDrawing({ box: around }) };
    let items = [draw], title = "Nothing I recognise here";
    if (thing) {
      const picture = cutOut(hit.box);
      title = hit.name;
      items = [...thingItems(thing, { changed: () => changed(), image: () => picture, example: () => startDrawing({ name: hit.name, box: hit.box }) }), draw]
        .concat(hit.cameras > 1 ? [{ text: "This is another one than the other cameras see", run: async () => {
          if (await attempt(() => call("/api/separate", { id: hit.id, camera: live.camera }))) changed();
          thaw();
        } }] : [])
        .map((item) => item && item !== draw && item.text !== "Add another example" ? { ...item, run: async () => { await item.run(); thaw(); } } : item);
    } else if (hit && hit.name === "person") {
      title = "Somebody";
      items = [{ note: "Name people on the Settings page." }, { text: "Open Settings", run: () => { location.href = "/settings#faces"; } }, draw];
    }
    openMenu(title, items, where, (chosen) => { if (!chosen) thaw(); });
  } catch (error) {
    notice(error.message);
    thaw();
  }
}

let press = 0, pressed = null;
$("frame").addEventListener("contextmenu", (event) => {
  event.preventDefault();
  if (mode !== "draw") pointAt(event, true);
});
$("frame").addEventListener("click", (event) => { pointAt(event, false); });
$("frame").addEventListener("pointerdown", (event) => {
  if (event.pointerType === "mouse") return;
  pressed = event;
  press = setTimeout(() => pointAt(event, true), 500);
});
$("frame").addEventListener("pointermove", (event) => {
  if (pressed && Math.hypot(event.clientX - pressed.clientX, event.clientY - pressed.clientY) > 10) clearTimeout(press);
});
for (const over of ["pointerup", "pointercancel"]) $("frame").addEventListener(over, () => clearTimeout(press));

$("capture").onclick = async () => {
  $("capture").disabled = true;
  await attempt(() => call("/api/capture", {}));
  setTimeout(refresh, 300);
};
