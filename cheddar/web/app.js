"use strict";
const $ = (id) => document.getElementById(id);
const post = (path, body, headers = {}) => fetch(path, { method: "POST", body, headers: { "X-Cheddar": "1", ...headers } });

let after = 0, ghost = false, browserCamera = false, shown = "";
let device = null; // {stream, video, context, timer} while this device's camera and microphone are in use
let speaking = false;

// ---- conversation -----------------------------------------------------------

function addLine(entry) {
  const item = document.createElement("li");
  const mine = entry.text.startsWith("you");
  item.className = mine ? "you" : "";
  item.append(entry.text.replace(/^(you|cheddar)( \([^)]*\))?: /, ""));
  if (entry.snapshot) item.append(document.createElement("br"), pictureButton(entry.snapshot));
  const log = $("log");
  log.append(item);
  while (log.children.length > 200) log.firstChild.remove();
  log.scrollTop = log.scrollHeight;
}

function pictureButton(file) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Show picture";
  button.onclick = () => {
    $("viewer").querySelector("img").src = "/snapshot/" + encodeURIComponent(file);
    $("viewer").showModal();
  };
  return button;
}

async function say(text) {
  try {
    const response = await post("/api/say", JSON.stringify({ text }));
    if (!response.ok) addLine({ text: (await response.json()).error });
  } catch {
    addLine({ text: "I can't reach Cheddar. Is it still running?" });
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

// ---- what Cheddar knows ---------------------------------------------------------

let refreshing = false;
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await fetch("/api/state?after=" + after);
    const state = await response.json();
    if (!response.ok) throw new Error(state.error);
    for (const entry of state.lines) {
      after = Math.max(after, entry.n);
      addLine(entry);
    }
    show(state);
  } catch (error) {
    $("status").textContent = error instanceof TypeError ? "Not connected" : error.message;
  }
  refreshing = false;
}

function show(state) {
  if (ghost && !state.ghost && device) startCamera();
  if (!ghost && state.ghost && device) stopCamera();
  ghost = state.ghost;
  browserCamera = state.browser_camera;
  $("ghost").setAttribute("aria-pressed", ghost);
  $("hint").hidden = ghost || state.camera !== "working";
  const people = state.people === 1 ? ", someone is here" : state.people ? `, ${state.people} people here` : "";
  $("status").textContent = ghost ? "Ghost mode: not watching or recording"
    : state.problem ? "Problem: " + state.problem
    : state.camera === "working" ? (state.dark ? "Too dark to see much" : "Watching" + people)
    : state.camera === "none" ? "No camera" : "Camera: " + state.camera;
  $("device").hidden = !navigator.mediaDevices;
  const key = JSON.stringify([state.things, state.furniture]);
  if (key === shown) return;
  shown = key;
  $("things").replaceChildren(...state.things.map((thing) => {
    const item = document.createElement("li"), words = document.createElement("div");
    const name = document.createElement("strong"), where = document.createElement("span");
    name.textContent = thing.name + (thing.important ? " (reminder on)" : "");
    where.textContent = thing.told ? "Not seen yet" : thing.visible ? thing.place : `Last seen ${thing.place}, ${thing.when}`;
    if (!thing.visible && !thing.told) item.className = "gone";
    words.append(name, where);
    item.append(words);
    if (thing.snapshot) item.append(pictureButton(thing.snapshot));
    return item;
  }));
  if (!state.things.length) {
    const item = document.createElement("li");
    item.textContent = "Nothing yet. Things show up here once I've seen them for a few seconds.";
    $("things").append(item);
  }
  $("furniture").textContent = state.furniture.length ? "Furniture I use as landmarks: " + state.furniture.join(", ") + "." : "";
}
setInterval(refresh, 1500);
refresh();

// The picture stops for good if the connection drops, so ask for it again.
$("stream").onerror = () => setTimeout(() => { $("stream").src = "/stream?" + Date.now(); }, 2000);

// ---- teaching by drawing a box ------------------------------------------------------

let start = null, box = null;
const inside = (event) => {
  const area = $("stream").getBoundingClientRect();
  return [(event.clientX - area.left) / area.width, (event.clientY - area.top) / area.height]
    .map((v) => Math.max(0, Math.min(1, v)));
};
function endTeaching() {
  box = null;
  $("selection").hidden = $("teach").hidden = true;
}
$("frame").onpointerdown = (event) => {
  if ($("hint").hidden) return;
  start = inside(event);
  $("frame").setPointerCapture(event.pointerId);
};
$("frame").onpointermove = (event) => {
  if (!start) return;
  const [x, y] = inside(event);
  box = [Math.min(x, start[0]), Math.min(y, start[1]), Math.max(x, start[0]), Math.max(y, start[1])];
  Object.assign($("selection").style, {
    left: box[0] * 100 + "%", top: box[1] * 100 + "%",
    width: (box[2] - box[0]) * 100 + "%", height: (box[3] - box[1]) * 100 + "%",
  });
  $("selection").hidden = false;
};
$("frame").onpointerup = () => {
  start = null;
  if (!box || box[2] - box[0] < 0.02 || box[3] - box[1] < 0.02) return endTeaching();
  $("teach").hidden = false;
  $("teach-name").focus();
};
$("frame").onpointercancel = () => { start = null; endTeaching(); };
$("teach-cancel").onclick = endTeaching;
$("teach").onsubmit = async (event) => {
  event.preventDefault();
  const name = $("teach-name").value.trim();
  if (!name || !box) return;
  const response = await post("/api/teach", JSON.stringify({ name, box }));
  if (!response.ok) addLine({ text: (await response.json()).error });
  endTeaching();
  refresh();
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
