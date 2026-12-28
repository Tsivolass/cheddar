"use strict";
let state = null, times = [], chosen = "", playing = 0;

const clock = (ms) => {
  const then = new Date(ms), today = new Date().toDateString() === then.toDateString();
  return `${today ? "Today" : then.toLocaleDateString("en-GB", { weekday: "long" })} at ${then.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" })}`;
};
const item = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), ...buttons);

async function reload() {
  try {
    state = await call("/api/rewind");
  } catch (error) {
    setText($("nothing"), error.message);
    return;
  }
  const { cameras, clips, events = [] } = state, any = cameras.length + clips.length > 0;
  setText($("nothing"), any ? "" : state.on ? "No pictures yet. Look again in a minute." : state.camera ? "Rewind is off. You can switch it on in Settings, or say: turn on rewind." : "I need a camera for that.");
  $("nothing").hidden = any;
  $("player").hidden = $("erase").hidden = !any;
  $("cameras").hidden = cameras.length + (chosen.startsWith("clip-") ? 1 : 0) < 2;
  keyed($("cameras"), cameras, (c) => c.id, (c) => button(sentence(c.name), () => open(c.id)), (node, c) => node.setAttribute("aria-pressed", c.id === chosen));
  $("moments-panel").hidden = !events.length || !cameras.length;
  keyed($("moments"), events, (e) => e.id, (e) => item(button("Show", () => attempt(async () => { const m = await call("/api/rewind/moment?event=" + e.id); await open(m.id, m.at); }), { "aria-label": `Show when the ${e.name} ${e.how}` })), (node, e) => {
    setText(node.firstChild.firstChild, `${sentence(e.name)} ${e.how}`);
    setText(node.firstChild.lastChild, clock(e.at));
  });
  $("clips-panel").hidden = !clips.length;
  keyed($("clips"), clips, (c) => c.id, (c) => item(button("Play", () => open(c.id).then(() => play(true))), button("Delete", async () => {
    await attempt(() => call("/api/rewind/erase", { clip: c.id }));
    if (chosen === c.id) chosen = "";
    start();
  }, { className: "danger", "aria-label": `Delete the clip of ${c.when}` })), (node, c) => {
    setText(node.firstChild.firstChild, c.about || "Someone was here.");
    setText(node.firstChild.lastChild, c.when);
  });
}

/** Show a camera or a clip, at a moment if there is one. */
async function open(id, at = 0) {
  play(false);
  const found = (await call(`/api/rewind/frames?id=${encodeURIComponent(id)}${at ? "&around=" + at : ""}`)).times;
  if (!found.length) { notice("I have no pictures of that any more."); return; }
  chosen = id;
  times = found;
  $("tape-slider").max = times.length - 1;
  const n = at ? times.findIndex((t) => t >= at) : id.startsWith("clip-") ? 0 : times.length - 1;
  show(n < 0 ? times.length - 1 : n);
  setText($("about"), state.clips.find((c) => c.id === id)?.about || "");
  [...$("cameras").children].forEach((node) => node.setAttribute("aria-pressed", node.dataset.key === id));
  $("tape").scrollIntoView({ block: "nearest" });
}
function show(n) {
  n = Math.min(times.length - 1, Math.max(0, n));
  $("tape-slider").value = n;
  $("tape-slider").setAttribute("aria-valuetext", clock(times[n]));
  $("tape-picture").src = `/tape/${chosen}/${String(times[n]).padStart(13, "0")}.jpg`;
  setText($("tape-at"), clock(times[n]));
}
const here = () => Number($("tape-slider").value);
function play(on) {
  clearInterval(playing);
  playing = on ? setInterval(() => (here() >= times.length - 1 ? play(false) : $("tape-picture").complete && show(here() + 1)), 250) : 0;
  setText($("play"), on ? "Stop" : "Play");
}
$("play").onclick = () => { if (!playing && here() >= times.length - 1) show(0); play(!playing); };
$("back").onclick = () => { play(false); show(here() - 1); };
$("on").onclick = () => { play(false); show(here() + 1); };
$("tape-slider").oninput = () => { play(false); show(here()); };
$("erase").onclick = async () => {
  if (await confirmFirst("Delete all of it?", "The last 24 hours and all clips.", "Delete", () => call("/api/rewind/erase", {}))) { chosen = ""; start(); }
};

async function start() {
  await reload();
  if (!state || $("player").hidden) return;
  const [, id, at] = location.hash.match(/^#(clip-\d+-[0-9a-f]+|[0-9a-f]{10})(?:-(\d+))?$/) || [];
  await attempt(async () => {
    await open(id && !chosen ? id : state.cameras[0]?.id || state.clips[0].id, id && !chosen ? Number(at || 0) : 0);
    if (id) play(true);
  });
}
window.onhashchange = () => { chosen = ""; start(); };
start();
