"use strict";
// This device's camera, and its microphone if wanted. What was chosen stays in this browser.
const PAUSE = 200;           // ms between pictures
const kept = JSON.parse(localStorage.getItem("camera") || "{}");
const keep = (changes) => { Object.assign(kept, changes); localStorage.setItem("camera", JSON.stringify(kept)); };
const newToken = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
if (!kept.token) keep({ token: newToken() });
const mine = { "X-Device": kept.token };

let run = null;              // {video: stream} while this device is a camera
let sound = null;            // {microphone, context} while it listens
let ghost = false, speaking = false, after = null, awake = null;

const usualName = () => (/iPad|Tablet/i.test(navigator.userAgent) ? "tablet" : /iPhone/i.test(navigator.userAgent) ? "iphone"
  : /Android|Mobile/i.test(navigator.userAgent) ? "phone" : "laptop");
const reason = (error) => (error.name === "NotAllowedError" ? "This browser isn't allowed to use it. Allow it with the icon in the address bar, then try again."
  : error.name === "NotReadableError" ? "Another program is using it. Close that one, then try again."
  : error.name === "NotFoundError" || error.name === "OverconstrainedError" ? "This device has none that works. Choose another one." : error.message);

// ---- the camera ----------------------------------------------------------------------

async function openCamera() {
  const size = { width: { ideal: 1920 }, height: { ideal: 1080 } };
  run.video?.getTracks().forEach((track) => track.stop());
  run.video = null;
  const wanted = kept.lens ? { deviceId: { exact: kept.lens } } : { facingMode: "environment" };
  let video;
  try {
    video = await navigator.mediaDevices.getUserMedia({ video: { ...size, ...wanted } });
  } catch (error) {
    if (!kept.lens || error.name === "NotAllowedError") throw error;
    keep({ lens: "" });     // that one is gone
    video = await navigator.mediaDevices.getUserMedia({ video: { ...size, facingMode: "environment" } });
  }
  if (!run || ghost) return video.getTracks().forEach((track) => track.stop());
  run.video = video;
  $("preview").srcObject = video;
  await $("preview").play().catch(() => {});
  await listDevices();
}

async function send(session) {
  const canvas = document.createElement("canvas"), video = $("preview");
  let said = "";
  while (run === session) {
    const tell = (words) => { if (words !== said) setText($("status"), said = words); };
    try {
      if (ghost) {
        const state = await call("/api/state?after=999999999");
        if (!state.ghost && run === session) { ghost = false; await openCamera(); }
      } else if (session.video?.active && video.videoWidth && !document.hidden) {
        canvas.width = video.videoWidth;
        canvas.height = video.videoHeight;
        canvas.getContext("2d").drawImage(video, 0, 0);
        const picture = await new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85));
        const response = await post("/api/frame", picture, mine), answer = await response.json();
        if (response.status === 409) { stop(); return notice(answer.error); }
        ghost = Boolean(answer.ghost);
        if (ghost) session.video.getTracks().forEach((track) => track.stop());
        tell(ghost ? "Ghost mode is on, so this camera is off. It starts again by itself." : `Cheddar is watching through this device: ${kept.name}, in the ${kept.room}.`);
      } else if (!document.hidden && !session.video?.active) await openCamera();
    } catch (error) {
      tell(error instanceof TypeError || /reach/.test(error.message) ? "I can't reach Cheddar. I'll keep trying." : reason(error));
      await new Promise((done) => setTimeout(done, 2000));
    }
    await new Promise((done) => setTimeout(done, ghost ? 2000 : PAUSE));
  }
}

async function stayAwake() {
  if (!run || document.hidden || !navigator.wakeLock) return;
  try { awake = await navigator.wakeLock.request("screen"); } catch { /* a low battery, for example */ }
}
document.addEventListener("visibilitychange", stayAwake);

async function start() {
  const place = await call("/api/join", { token: kept.token, name: kept.name, room: kept.room });
  keep({ ...place, on: true });
  const session = run = { video: null };
  $("setup").hidden = true;
  $("running").hidden = false;
  setText($("status"), "Starting the camera");
  stayAwake();
  try {
    await openCamera();
  } catch (error) {
    stop();
    throw new Error("I can't use this device's camera. " + reason(error));
  }
  send(session);
}

function stop() {
  run?.video?.getTracks().forEach((track) => track.stop());
  run = null;
  deaf();
  awake?.release().catch(() => {});
  awake = null;
  keep({ on: false });
  $("setup").hidden = false;
  $("running").hidden = true;
}

/** The names of cameras and microphones, which a browser only tells once one of them is in use. */
async function listDevices() {
  const devices = await navigator.mediaDevices.enumerateDevices();
  const fill = (list, kind, chosen) => {
    const found = devices.filter((d) => d.kind === kind && d.deviceId);
    list.replaceChildren(...found.map((d, i) => el("option", { value: d.deviceId }, d.label || `Number ${i + 1}`)));
    if (chosen && found.some((d) => d.deviceId === chosen)) list.value = chosen;
  };
  fill($("lens"), "videoinput", run?.video?.getVideoTracks()[0]?.getSettings().deviceId);
  fill($("microphone"), "audioinput", sound?.microphone?.getAudioTracks()[0]?.getSettings().deviceId || kept.microphone);
}

$("lens").onchange = () => {
  keep({ lens: $("lens").value });
  openCamera().catch((error) => notice(reason(error)));
};
$("setup").onsubmit = async (event) => {
  event.preventDefault();
  keep({ name: $("name").value.trim(), room: $("room").value.trim() });
  $("start").disabled = true;
  await attempt(start);
  $("start").disabled = false;
};
$("stop").onclick = stop;

// ---- the microphone --------------------------------------------------------------------

async function listen() {
  const chosen = kept.microphone ? { deviceId: { ideal: kept.microphone } } : {};
  const microphone = await navigator.mediaDevices.getUserMedia({
    audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, ...chosen } });
  const context = new AudioContext();
  const here = sound = { microphone, context };
  await context.audioWorklet.addModule("/recorder.js");
  const recorder = new AudioWorkletNode(context, "recorder", { numberOfOutputs: 0 });
  recorder.port.onmessage = ({ data }) => { if (sound === here) sendSound(speaking ? new Int16Array(0) : data, context.sampleRate); };
  context.createMediaStreamSource(microphone).connect(recorder);
  $("hear").setAttribute("aria-pressed", "true");
  setText($("hear"), "Stop listening");
  $("log").hidden = false;
  talk(here);
  await listDevices();
}

function deaf() {
  sound?.microphone.getTracks().forEach((track) => track.stop());
  sound?.context.close();
  sound = null;
  speaking = false;
  $("hear").setAttribute("aria-pressed", "false");
  setText($("hear"), "Talk to Cheddar with this device");
}

$("hear").onclick = async () => {
  if (sound) return deaf();
  try {
    await listen();
    notice("I'm listening. Say: hey Cheddar, then your question.");
  } catch (error) {
    deaf();
    notice("I can't use this device's microphone. " + reason(error));
  }
};
$("microphone").onchange = async () => {
  keep({ microphone: $("microphone").value });
  if (!sound) return;
  deaf();
  $("hear").onclick();
};

/** Show the conversation while listening. */
async function talk(here) {
  while (sound === here) {
    try {
      const { lines } = await call("/api/state?after=" + (after ?? 0));
      for (const line of after === null ? [] : lines) {
        $("log").append(el("li", { className: line.text.startsWith("you") ? "you" : "" }, line.text.replace(/^(you|cheddar)( \([^)]*\))?: /, "")));
        $("log").scrollTop = $("log").scrollHeight;
      }
      after = Math.max(after ?? 0, ...lines.map((line) => line.n));
    } catch { /* the next try may work */ }
    await new Promise((done) => setTimeout(done, 1500));
  }
}

let sending = Promise.resolve();
function sendSound(samples, rate) {
  // One at a time, so blocks arrive in the order they were spoken.
  sending = sending.then(async () => {
    if (!sound) return;
    try {
      const response = await post("/api/audio", samples, { "X-Rate": String(rate), ...mine });
      if (!response.ok) return;
      const answer = await response.json();
      if (answer.taken && sound) {
        deaf();
        notice("Another device is listening already. Stop it there first.");
      }
      answer.say.forEach(play);
    } catch { /* Cheddar is restarting; keep trying */ }
  });
}

let playing = Promise.resolve();
function play(id) {
  speaking = true;
  playing = playing.then(async () => {
    try {
      const response = await fetch("/api/speech/" + id);
      const { context } = sound;
      const words = await context.decodeAudioData(await response.arrayBuffer());
      const source = context.createBufferSource();
      source.buffer = words;
      source.connect(context.destination);
      source.start();
      await new Promise((done) => {
        source.onended = done;
        setTimeout(done, words.duration * 1000 + 1500); // never stay deaf if the browser forgets to say so
      });
    } catch { /* it was switched off, or the sound has expired */ }
  });
  const last = playing;
  last.then(() => setTimeout(() => { if (last === playing) speaking = false; }, 250));
}

// ---- opening the page --------------------------------------------------------------------

(async () => {
  if (!navigator.mediaDevices) {
    $("cannot").hidden = false;
    $("cannot").append("This browser only lends its camera to a private https address. On the computer that runs Cheddar, open ",
      el("strong", {}, "Settings, Phones"), " and scan the code there with this device.");
    return;
  }
  $("name").value = kept.name || usualName();
  $("setup").hidden = false;
  try {
    const { rooms } = await call("/api/state?after=999999999");
    $("rooms").replaceChildren(...rooms.map((r) => el("option", { value: r.name })));
    $("room").value = kept.room || rooms[0]?.name || "bedroom";
    if (kept.on) await start();
  } catch (error) {
    notice(error.message);
  }
})();
