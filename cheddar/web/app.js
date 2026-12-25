"use strict";
let after = 0, ghost = false, browserCamera = false;
let state = null;    // the last answer of /api/state
let room = null;     // the room on show
let device = null;   // {stream, video, context, timer} while this device's camera and microphone are in use
let speaking = false;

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
  refresh();
}

$("ask").onsubmit = (event) => {
  event.preventDefault();
  const words = $("words").value.trim();
  if (!words) return;
  $("words").value = "";
  say(words);
};
$("ghost").onclick = () => say(ghost ? "ghost mode off" : "ghost mode on");

// ---- talking to the PC's microphone ----------------------------------------------

let listeningUntil = 0;
$("listen").onclick = () => attempt(async () => {
  const answer = await call("/api/listen", {});
  listeningUntil = Date.now() + 8000;
  setText($("heard"), "Listening. Just say it, no need for my name.");
  refresh();
  return answer;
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

let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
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
  refreshing = false;
}

function show() {
  if (ghost && !state.ghost && device) startCamera();
  if (!ghost && state.ghost && device) stopCamera();
  ghost = state.ghost;
  browserCamera = state.rooms.some((r) => r.browser);
  $("ghost").setAttribute("aria-pressed", ghost);
  $("device").hidden = !navigator.mediaDevices;
  setText($("status"), statusWords());
  if (!state.rooms.some((r) => r.name === room)) showRoom(state.rooms.length ? state.rooms[0].name : null);
  showRooms();
  if (ghost && mode) thaw();
  $("capture").disabled = ghost || !state.rooms.some((r) => r.camera === "working");
  $("draw").disabled = !canFreeze();
  $("later").hidden = !state.captures;
  setText($("later"), `${state.captures} to name`);
  setText($("hint"), mode === "draw" ? "Drag a box around the thing. Pull the corners to adjust it."
    : ghost ? "Ghost mode is on, so I'm not watching or saving anything."
    : canFreeze() ? (matchMedia("(pointer: coarse)").matches ? "Tap something I recognise to change it."
      : "Drag a box around something to teach it to me. Right-click something I recognise to change it.") : "");
  showVoice(state.voice);
  showTwins();
  showThings();
}

function statusWords() {
  if (ghost) return "Ghost mode: not watching or recording";
  if (state.problem) return "Problem: " + state.problem;
  if (!state.rooms.length) return "No camera";
  const several = state.rooms.length > 1;
  const broken = state.rooms.filter((r) => r.camera !== "working");
  if (broken.length) return broken.map((r) => (several ? sentence(r.name) + " camera: " : "Camera: ") + r.camera).join(". ");
  if (state.rooms.every((r) => r.dark)) return "Too dark to see much";
  const people = state.rooms.reduce((sum, r) => sum + r.people, 0);
  return "Watching" + (several ? ` ${state.rooms.length} rooms` : "") + (people === 1 ? ", someone is here" : people ? `, ${people} people here` : "");
}

function showRooms() {
  $("rooms").hidden = state.rooms.length < 2;
  keyed($("rooms"), state.rooms, (r) => r.name, (r) => button("", () => showRoom(r.name)), (node, r) => {
    node.setAttribute("aria-pressed", r.name === room);
    setText(node, sentence(r.name) + (ghost || r.camera === "working" ? (r.dark && !ghost ? " (dark)" : "") : " (no picture)"));
  });
}

const roomQuery = () => (room ? "?room=" + encodeURIComponent(room) : "?");
function showRoom(name) {
  if (name === room) return;
  thaw();
  room = name;
  $("stream").src = "/stream" + roomQuery();
  $("stream").alt = room ? `Live picture of the ${room}` : "Live picture from the camera";
  if (state) showRooms();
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

setInterval(refresh, 1500);
setInterval(() => { if (Date.now() < listeningUntil) refresh(); }, 300);
refresh();

// Leave room below a tall picture for the name form.
$("stream").onload = () => { $("frame").style.maxWidth = `calc(62vh * ${$("stream").naturalWidth / $("stream").naturalHeight})`; };
// The picture stops for good if the connection drops, so ask for it again.
$("stream").onerror = () => setTimeout(() => { $("stream").src = "/stream" + roomQuery() + "&" + Date.now(); }, 2000);

// ---- pointing at the picture ----------------------------------------------------------
// While somebody decides, the picture stands still, so that a box means what they saw.

let mode = null;      // null, "menu" or "draw"
let frozen = null;    // {still, room, boxes}
let freezing = null;  // the promise of it
let fields = null;    // the name form, while drawing

const canFreeze = () => !ghost && Boolean(state && state.rooms.some((r) => r.name === room && r.camera === "working"));

async function lookNow() {
  return call("/api/live" + roomQuery());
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
  if (await attempt(() => call("/api/teach", { ...fields.read(), box: drawing.box, still: frozen.still, room: frozen.room }))) thaw();
  if (go) go.disabled = false;
  changed();
};
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && mode === "draw" && !busy()) { thaw(); show(); }
});

async function addExample(thing) {
  showRoom(thing.room);
  try {
    const live = await lookNow(), found = live.boxes.find((b) => b.id === thing.id);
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

// ---- this device's camera and microphone ------------------------------------------------

async function startCamera() {
  if (!browserCamera || device.camera) return;
  try {
    device.camera = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 1920 }, height: { ideal: 1080 }, facingMode: "environment" } });
  } catch (error) {
    return addLine({ text: "I can't use this device's camera: " + error.message });
  }
  const video = document.createElement("video"), canvas = document.createElement("canvas");
  video.muted = video.playsInline = true;
  video.srcObject = device.camera;
  await video.play();
  const mine = device.camera;
  const send = async () => {
    if (!device || device.camera !== mine) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    canvas.getContext("2d").drawImage(video, 0, 0);
    const picture = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85));
    try {
      if (picture) await post("/api/frame", picture);
    } catch { /* Cheddar is restarting; keep trying */ }
    setTimeout(send, 200);
  };
  send();
}

function stopCamera() {
  device.camera?.getTracks().forEach((track) => track.stop());
  device.camera = null;
}

async function startMicrophone() {
  const microphone = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  const context = new AudioContext();
  await context.audioWorklet.addModule("/recorder.js");
  const recorder = new AudioWorkletNode(context, "recorder", { numberOfOutputs: 0 });
  recorder.port.onmessage = ({ data }) => sendSound(speaking ? new Int16Array(0) : data, context.sampleRate);
  context.createMediaStreamSource(microphone).connect(recorder);
  Object.assign(device, { microphone, context });
}

let sending = Promise.resolve();
function sendSound(samples, rate) {
  // One at a time, so blocks arrive in the order they were spoken.
  sending = sending.then(async () => {
    try {
      const response = await post("/api/audio", samples, { "X-Rate": String(rate) });
      if (response.ok) (await response.json()).say.forEach(play);
    } catch { /* Cheddar is restarting; keep trying */ }
  });
}

let playing = Promise.resolve();
function play(id) {
  speaking = true;
  playing = playing.then(async () => {
    try {
      const response = await fetch("/api/speech/" + id);
      const sound = await device.context.decodeAudioData(await response.arrayBuffer());
      const source = device.context.createBufferSource();
      source.buffer = sound;
      source.connect(device.context.destination);
      source.start();
      await new Promise((done) => {
        source.onended = done;
        setTimeout(done, sound.duration * 1000 + 1500); // never stay deaf if the browser forgets to say so
      });
    } catch { /* the device was switched off, or the sound has expired */ }
  });
  const mine = playing;
  mine.then(() => setTimeout(() => { if (mine === playing) speaking = false; }, 250));
}

$("device").onclick = async () => {
  if (device) {
    stopCamera();
    device.microphone?.getTracks().forEach((track) => track.stop());
    device.context?.close();
    device = null;
    $("device").textContent = "Use this device";
    $("device").setAttribute("aria-pressed", "false");
    return;
  }
  device = {};
  $("device").textContent = "Stop using this device";
  $("device").setAttribute("aria-pressed", "true");
  if (!ghost) startCamera();
  try {
    await startMicrophone();
    addLine({ text: "I'm listening. Say: hey Cheddar, then your question." });
  } catch (error) {
    addLine({ text: "I can't use this device's microphone: " + error.message });
  }
};
