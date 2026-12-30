"use strict";
// This browser as a phone: it rings while the page is open, and it can call. Cheddar's app does the same also while it is closed.
const inApp = navigator.userAgent.includes("CheddarApp");
const newToken = () => [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
const kept = localStorage.getItem("handset") || newToken();
localStorage.setItem("handset", kept);

let line = null, wait = 1000;       // the WebSocket, and how long until it is tried again
let now = null;                     // {id, name, state: "ringing", "calling", "answering" or "talking"}
let sound = null, muted = false, bell = null;

const reason = (error) => (error.name === "NotAllowedError" ? "This browser isn't allowed to use the microphone. Allow it for this page, then try again."
  : error.name === "NotFoundError" ? "I can't find a microphone here." : error.message);
const tell = (event, more = {}) => line?.readyState === WebSocket.OPEN && line.send(JSON.stringify({ event, ...more }));

function show(words) {
  const incoming = now?.state === "ringing";
  $("ringing").hidden = !now;
  $("numbers").querySelectorAll("button").forEach((b) => { b.disabled = Boolean(now); });
  if (!now) return;
  setText($("who"), now.name);
  setText($("how"), words ?? (now.away ? "Connecting again" : { ringing: now.words || "is calling you", calling: "Calling", answering: "Connecting", talking: "You're talking" }[now.state]));
  $("answer").hidden = !incoming;
  $("mute").hidden = now.state !== "talking";
  setText($("end"), incoming ? "Decline" : "Hang up");
}

// ---- the sound ----------------------------------------------------------------------------------------

async function open_() {
  const context = new AudioContext();       // at once, while the press on the button still counts
  const mine = sound = { context };
  try {
    mine.microphone = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    await context.audioWorklet.addModule("/line.js");
    mine.node = new AudioWorkletNode(context, "line", { outputChannelCount: [1] });
    mine.node.port.onmessage = ({ data }) => { if (now?.state === "talking" && !muted && line?.readyState === WebSocket.OPEN && line.bufferedAmount < 32000) line.send(data); };
    context.createMediaStreamSource(mine.microphone).connect(mine.node).connect(context.destination);
    await context.resume();
  } catch (error) {
    if (sound === mine) close_();
    else shut(mine);
    throw new Error(reason(error));
  }
  if (sound !== mine) shut(mine);           // it was over before the microphone was there
}
const shut = (s) => { s.microphone?.getTracks().forEach((track) => track.stop()); s.context.close().catch(() => {}); };
function close_() {
  if (sound) shut(sound);
  sound = null;
}

/** Two soft notes. A browser only allows that once somebody has touched the page. */
function ring(on) {
  clearInterval(bell?.timer);
  bell?.context.close().catch(() => {});
  bell = null;
  if (!on) return navigator.vibrate?.(0);
  const context = new AudioContext();
  const once = () => {
    navigator.vibrate?.([400, 200, 400]);
    [659, 880, 659, 880].forEach((note, i) => {
      const from = context.currentTime + i * 0.22, tone = context.createOscillator(), loud = context.createGain();
      tone.frequency.value = note;
      loud.gain.setValueAtTime(0.25, from);
      loud.gain.exponentialRampToValueAtTime(0.001, from + 0.21);
      tone.connect(loud).connect(context.destination);
      tone.start(from);
      tone.stop(from + 0.22);
    });
  };
  bell = { context, timer: setInterval(once, 2500) };
  once();
}

// ---- the line -----------------------------------------------------------------------------------------

function over(words) {
  clearTimeout(now?.away);
  now = null;
  ring(false);
  close_();
  show();
  if (words) notice(words);
}

/** The line broke off. That happens now and then, so a call waits for it a little. */
function broken() {
  if (now.state === "ringing") return over("The connection broke off.");       // it rings again when I'm back
  now.away ||= setTimeout(() => over("The connection broke off."), 20000);
  show();
}
function back() {
  clearTimeout(now.away);
  now.away = 0;
  show();
}

const HAPPENS = {
  welcome: ({ people, name }) => {
    wait = 1000;
    setText($("status"), `Connected as ${name}. While this page is open, it rings here.`);
    keyed($("numbers"), people, (p) => p.id, (p) => button(p.name, () => dial(p), { className: "big" }), (node, p) => setText(node, p.name));
    show();
  },
  ring: ({ id, name, words }) => { now = { id, name, words, state: "ringing" }; ring(true); show(); },
  calling: ({ id }) => { if (now) { now.id = id; back(); } else tell("end", { id }); },
  talking: ({ id }) => { if (now?.id === id) { back(); if (now.state === "talking") return; now.state = "talking"; muted = false; $("mute").setAttribute("aria-pressed", false); show(); } },
  stop: ({ id, text }) => { if (!now?.id || !id || now.id === id) over(text); },
  named: ({ name }) => setText($("status"), `Connected as ${name}. While this page is open, it rings here.`),
  removed: ({ text }) => { wait = 0; setText($("status"), text || "This phone was removed. Open the page again to connect it anew."); },
};

function connect() {
  const mine = line = new WebSocket(location.origin.replace("http", "ws") + "/api/line");
  mine.binaryType = "arraybuffer";
  mine.onopen = () => tell("hello", { id: kept, app: "browser", stays: true, ...(now && now.state !== "ringing" ? { call: now.id } : {}), name: /iPhone/.test(navigator.userAgent) ? "iPhone browser" : /Android/.test(navigator.userAgent) ? "Android browser" : "Computer browser" });
  mine.onmessage = ({ data }) => {
    if (typeof data !== "string") { sound?.node?.port.postMessage(data, [data]); return; }
    const said = JSON.parse(data);
    HAPPENS[said.event]?.(said);
  };
  mine.onclose = () => {
    if (line !== mine) return;
    line = null;
    if (now) broken();
    if (!wait) return;
    if (now) wait = 1000;
    setText($("status"), "I can't reach Cheddar. I'll keep trying.");
    setTimeout(connect, wait);
    wait = Math.min(30000, wait * 2);
  };
}
setInterval(() => { if (now) tell("ping"); }, 4000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && !line && wait && !inApp) { wait = 1000; connect(); } });

const dial = (person) => attempt(async () => {
  now = { id: "", name: person.name, state: "calling" };
  show();
  try {
    await open_();
  } catch (error) {
    over();
    throw error;
  }
  if (now && line) tell("dial", { to: person.id });
  else if (now) over("I can't reach Cheddar.");
});
$("answer").onclick = () => attempt(async () => {
  const call_ = now;
  ring(false);
  call_.state = "answering";
  show();
  try {
    await open_();
  } catch (error) {
    tell("decline", { id: call_.id });
    over();
    throw error;
  }
  if (now === call_) tell("answer", { id: call_.id });
});
$("end").onclick = () => {
  if (now?.id) tell(now.state === "ringing" ? "decline" : "end", { id: now.id });
  over();
};
$("mute").onclick = () => {
  muted = !muted;
  $("mute").setAttribute("aria-pressed", muted);
};

// ---- the app, or this browser instead --------------------------------------------------------------------

attempt(async () => {
  const { people, pair, apk, app } = await call("/api/ringing");
  if (inApp) {      // the app rings by itself, and only has to know who to call
    $("people").hidden = false;
    setText($("status"), "");
    const own = Number(/CheddarApp\/(\d+)/.exec(navigator.userAgent)[1]);
    if (own < app && apk && /Android/.test(navigator.userAgent)) {
      $("app").hidden = false;
      setText($("app-words"), "There is a newer app. Get it in the browser, then open it once.");
      $("app-get").hidden = false;
      $("app-get").removeAttribute("download");
      $("app-get").href = "cheddar://update";
    }
    keyed($("numbers"), people, (p) => p.id, (p) => el("a", { className: "button big", href: `cheddar://dial?to=${encodeURIComponent(p.id)}&name=${encodeURIComponent(p.name)}` }, p.name));
    return;
  }
  const android = /Android/.test(navigator.userAgent), iphone = /iPhone|iPad/.test(navigator.userAgent);
  $("app").hidden = !(android || iphone);
  $("app-get").hidden = !(android && apk);
  $("app-pair").hidden = !pair;
  $("app-pair").href = pair;
  setText($("app-words"), android ? "Get the app, open it once, then come back and press Connect the app." : "How to get it on an iPhone is on the Tools page, under My phone. When it is installed, press Connect the app.");
  if (!window.isSecureContext || !window.AudioWorkletNode || !navigator.mediaDevices) {
    $("cannot").hidden = false;
    return setText($("cannot"), "This browser can't use a microphone here. Open my page through the link on the Settings page, under Phones.");
  }
  $("people").hidden = false;
  connect();
});
