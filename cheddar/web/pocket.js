"use strict";
// Cheddar's app. The page is the same on both kinds of phone, and what only a phone can do goes through cheddar:// links to the app around it.
const inApp = navigator.userAgent.includes("CheddarApp"), android = /Android/.test(navigator.userAgent);
const phone = new URLSearchParams(location.search).get("phone") || sessionStorage.getItem("phone") || "";
sessionStorage.setItem("phone", phone);
const say = async (text) => (await call("/api/say", { text })).text;
const link = (what, more = {}) => `cheddar://${what}?${new URLSearchParams(more)}`;

// ---- home -------------------------------------------------------------------------------------------------

const answer = (text) => { $("answer").hidden = !text; setText($("answer"), text); };

async function home() {
  let now;
  try {
    now = await call("/api/pocket");
  } catch (error) {
    setText($("home-line"), "I can't reach Cheddar");
    return waiting();
  }
  await sendKept();
  help(now.sos);
  setText($("home-line"), now.home);
  setText($("next-line"), now.next);
  $("guard").setAttribute("aria-checked", now.guard);
  setText($("guard-word"), now.guard ? "on" : "off");
  $("alert").hidden = !now.alert;
  if (now.alert) { setText($("alert-text"), now.alert.text); setText($("alert-ago"), sentence(now.alert.ago)); }
  $("shopping").hidden = !now.shopping.length;
  keyed($("shopping-list"), now.shopping, (s) => s, (s) => el("li", {}, button(s, () => attempt(async () => { await say(`take ${s} off the shopping list`); await home(); }))));
  keyed($("buttons"), [...now.buttons, "\u2026"], (b) => b, (b) => (b === "\u2026" ? button("Change these", () => changeButtons(), { className: "plain" }) : button(b, () => attempt(async () => answer(await say(b))))));
  $("buttons").dataset.said = JSON.stringify(now.buttons);
}

function changeButtons() {
  const field = el("textarea", { rows: 6, value: JSON.parse($("buttons").dataset.said).join("\n") });
  openDialog({ title: "Your buttons", body: [el("label", {}, "One sentence on each line, up to six. A button says it to me.", field)],
    run: async () => { await call("/api/pocket/buttons", { buttons: field.value.split("\n") }); await home(); } });
}

$("guard").onclick = () => attempt(async () => { answer((await call("/api/guard", { on: $("guard").getAttribute("aria-checked") !== "true" })).text); await home(); });
$("typed").onsubmit = (event) => {
  event.preventDefault();
  const words = $("words").value.trim();
  if (!words) return;
  $("words").value = "";
  answer("\u2026");
  attempt(async () => {
    try {
      answer(await say(words));
    } catch (error) {
      answer("");
      if (!error.offline) throw error;
      keep(words);
    }
  });
};

// Without internet: kept on the phone, and Cheddar gets it later.
const kept = () => { try { return JSON.parse(localStorage.getItem("later")) || []; } catch { return []; } };
const waiting = () => {
  const n = kept().length;
  $("waiting").hidden = !n;
  setText($("waiting"), `${n === 1 ? "One thing waits" : `${n} things wait`} on this phone. Cheddar gets ${n === 1 ? "it" : "them"} when you're back online.`);
};
function keep(text) {
  localStorage.setItem("later", JSON.stringify([...kept(), { text, at: Date.now() / 1000 }].slice(-100)));
  waiting();
}
let sending = false;
async function sendKept() {
  if (sending) return;
  sending = true;
  try {
    for (let [one] = kept(); one; [one] = kept()) {
      try {
        const { text } = await call("/api/onthego/late", one);
        answer(text);
      } catch (error) {
        if (error.offline) break;           // what Cheddar doesn't want is dropped, or it would block the rest
      }
      localStorage.setItem("later", JSON.stringify(kept().slice(1)));
    }
  } finally {
    sending = false;
    waiting();
  }
}

// ---- SOS -----------------------------------------------------------------------------------------------------

const map = (lat, lon) => (/iPhone|iPad/.test(navigator.userAgent) ? `https://maps.apple.com/?q=${lat},${lon}` : `https://maps.google.com/?q=${lat},${lon}`);
const dial = (id, name) => (inApp ? link("dial", { to: id, name }) : "/phone");

function help(from) {
  $("help").hidden = !from;
  if (!from) return;
  setText($("help-who"), `SOS from ${from.name}`);
  setText($("help-where"), [from.where, from.old ? `position ${from.old} minutes old` : "", from.ago].filter(Boolean).join(", "));
  $("help-map").hidden = !from.map;
  $("help-map").href = from.map ? map(...from.map.split("q=")[1].split(",")) : "#home";
  $("help-call").href = dial(from.id, from.name);
  setText($("help-call"), `Call ${from.name}`);
}

let holding = 0, sosFor = null;
async function sos() {
  $("sos").classList.remove("held");
  try { navigator.vibrate?.(200); } catch { /* not on every phone */ }
  answer("Sending SOS");
  try {
    const { text, id } = await call("/api/onthego/sos", { phone });
    answer(text);
    if (inApp) location.href = dial(id, sosFor?.name || "SOS");
  } catch (error) {
    answer(error.offline ? "I can't reach Cheddar, so nobody got it. Call 112." : error.message);
    if (await confirmFirst("Call 112?", "The SOS didn't go out.", "Call 112", () => {})) location.href = "tel:112";
  }
}
$("sos").onpointerdown = () => { $("sos").classList.add("held"); clearTimeout(holding); holding = setTimeout(() => { holding = 0; sos(); }, 3000); };
for (const over of ["pointerup", "pointercancel", "pointerleave"]) $("sos").addEventListener(over, () => { if (holding) { clearTimeout(holding); holding = 0; $("sos").classList.remove("held"); notice("Hold it for three seconds."); } });
$("sos").oncontextmenu = (event) => event.preventDefault();
$("sos").onclick = (event) => { if (event.detail === 0) confirmFirst("Send an SOS?", `${sosFor?.name}'s Cheddar rings.`, "Send SOS", sos); };       // from a keyboard or a screen reader
if (inApp) $("talk").href = link("dial", { to: "cheddar", name: "Cheddar" });

// ---- photos -------------------------------------------------------------------------------------------------

let stream = null, picture = null;       // the live camera, and the photo: a JPEG as base64
const stopCamera = () => { stream?.getTracks().forEach((t) => t.stop()); stream = null; };

async function openCamera() {
  $("camera").hidden = false;
  $("shoot").hidden = false;
  $("asks").hidden = $("said").hidden = $("taken").hidden = true;
  picture = null;
  stopCamera();
  const able = Boolean(navigator.mediaDevices?.getUserMedia);
  $("live").hidden = $("shutter").hidden = !able;
  if (!able) return $("file").click();        // the phone's own camera then
  try {
    const got = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment", width: { ideal: 1920 }, height: { ideal: 1080 } } });
    if ($("camera").hidden || picture) return got.getTracks().forEach((t) => t.stop());
    stream = $("live").srcObject = got;
    await $("live").play();
  } catch {
    $("live").hidden = $("shutter").hidden = true;
    notice("I can't use the camera here. Choose a photo from the gallery.");
  }
}
function closeCamera() {
  stopCamera();
  $("camera").hidden = true;
  if (location.hash === "#photo") location.replace("#home");
}
function took(jpeg) {
  picture = jpeg;
  stopCamera();
  $("taken").src = `data:image/jpeg;base64,${jpeg}`;
  $("taken").hidden = false;
  $("live").hidden = $("shoot").hidden = $("said").hidden = true;
  $("asks").hidden = false;
  $("note").value = "";
}
/** A photo that came from the phone's Share menu: the app calls this. */
window.sharedPhoto = (jpeg) => { $("camera").hidden = false; took(jpeg); };

$("photo").onclick = $("photo-new").onclick = () => openCamera();
$("shutter").onclick = () => { const v = $("live"); if (v.videoWidth) took(toJpeg(v, v.videoWidth, v.videoHeight, 1920, 0.9)); };
$("from-gallery").onclick = () => $("file").click();
$("file").onchange = () => attempt(async () => { const [file] = $("file").files; $("file").value = ""; if (file) took(await photoFrom(file, 1920)); });
$("again").onclick = () => openCamera();
$("camera-close").onclick = $("done").onclick = closeCamera;
$("asks").querySelectorAll("[data-do]").forEach((b) => { b.onclick = () => attempt(async () => {
  const what = b.dataset.do, note = $("note").value.trim(), all = $("asks").querySelectorAll("button");
  all.forEach((o) => { o.disabled = true; });
  $("said").hidden = false;
  setText($("said"), "Looking");
  try {
    const found = await call("/api/pocket/photo", { photo: picture, do: what, note: what === "learn" ? "" : note, phone });
    if (what === "learn") { $("said").hidden = true; learn(found, note); } else setText($("said"), found.text);
  } catch (error) {
    $("said").hidden = true;
    throw error;
  } finally {
    all.forEach((o) => { o.disabled = false; });
  }
}); });

function learn({ still, box }, name) {
  const image = el("img", { src: $("taken").src, alt: "Your photo", draggable: false }), frame = el("div", { className: "drawing" }, image), mark = drawable(frame);
  mark.set(box);
  const field = el("input", { value: name, maxLength: 60, required: true, placeholder: "my bike lock" });
  openDialog({ title: "Learn this", submit: "Learn it", body: [frame, el("p", { className: "hint" }, "The box should be around the thing. Draw a new one if it isn't."), el("label", {}, "What is it called?", field)],
    run: async () => {
      if (!mark.box) throw new Error("Draw a box around the thing first.");
      const { text } = await call("/api/pocket/learn", { still, box: mark.box, name: field.value });
      $("said").hidden = false;
      setText($("said"), text);
    } });
}

async function photos() {
  const { photos: rows } = await call("/api/pocket/photos");
  $("no-photos").hidden = rows.length > 0;
  keyed($("photos"), rows, (p) => p.id, (p) => el("button", { type: "button", onclick: () => viewPicture(picturePath(p.picture), p.words, [button("Delete this photo", async () => { if (await confirmFirst("Delete this photo?", p.words, "Delete it", () => call("/api/pocket/photos/remove", { id: p.id }))) { document.querySelector("dialog[open]")?.close(); photos(); } }, { className: "danger" })]) },
  el("img", { src: picturePath(p.picture), alt: "", loading: "lazy" }), p.words, el("span", { className: "hint" }, ` ${[p.place, p.ago].filter(Boolean).join(", ")}`)));
}

// ---- places --------------------------------------------------------------------------------------------------

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

async function onTheGo() {
  const now = await call(`/api/onthego?phone=${encodeURIComponent(phone)}`);
  sosFor = now.sos;
  $("sos").hidden = !now.sos;
  return now;
}

async function places() {
  const now = await onTheGo();
  $("car").hidden = !now.car;
  if (now.car) { setText($("car-where"), now.car.words); $("car-map").href = map(now.car.lat, now.car.lon); $("car-gone").onclick = () => attempt(async () => { await call("/api/onthego/park", { forget: now.car.id }); await places(); }); }
  $("tasks").hidden = !now.tasks.length;
  keyed($("tasks"), now.tasks, (t) => `${t.id} ${t.unknown}`, (t) => el("li", {}, el("span", {}, t.words, t.unknown ? el("span", { className: "hint" }, " I don't know where that is yet.") : ""),
    button("Cancel", () => attempt(async () => { await call("/api/onthego/task/remove", { id: t.id }); await places(); }))));
  $("no-devices").hidden = now.devices.length > 0;
  keyed($("devices"), now.devices, (d) => `${d.name} ${d.car}`, (d) => el("label", { className: "switch" }, el("input", { type: "checkbox", checked: d.car, onchange: (event) => attempt(() => call("/api/onthego/car", { name: d.name, on: event.target.checked })) }), el("span", {}, d.name)));
  const { phones, places: rows, plans, switches, home: known } = await call("/api/places");
  const mine = phones.find((p) => p.id === phone);
  $("gps-row").hidden = !inApp;
  $("gps-hint").hidden = inApp;
  $("gps").checked = Boolean(mine?.gps);
  $("save-place").hidden = $("park").hidden = $("devices-card").hidden = !mine?.gps;
  $("no-places").hidden = rows.length > 0;
  document.querySelectorAll("[data-switch]").forEach((s) => { s.checked = switches[s.dataset.switch]; s.disabled = !known; });
  keyed($("plans"), plans, (p) => `${p.id} ${p.leave}`, (p) => el("div", { className: "card plan" }, el("span", {}, `Leave ${p.leave}`, el("br"), el("span", { className: "hint" }, `${p.to} at ${p.at}${p.again ? ", every week" : ""}`)),
    button("Cancel", () => attempt(async () => { await call("/api/places/plan/remove", { id: p.id }); await places(); }))));
  keyed($("places"), rows, (p) => `${p.id} ${p.takes} ${p.lat} ${p.lon}`, (p) => el("div", { className: "card place" }, el("h3", {}, p.name), el("span", { className: "hint" }, p.takes),
    el("div", { className: "row" }, button("Going there", () => attempt(async () => { notice((await call("/api/places/say", { id: p.id })).text); })), button("Be there at", () => beThere(p)), button("Remind me there", () => remindThere(p)),
      el("a", { className: "button", target: "_blank", rel: "noreferrer", href: map(p.lat, p.lon) }, "Map"),
      button("Forget", () => confirmFirst(`Forget ${p.name}?`, "Its trips go too.", "Forget it", async () => { await call("/api/places/remove", { id: p.id }); await places(); }), { className: "danger" }))));
}
function remindThere(place) {
  const field = el("input", { required: true, maxLength: 120, placeholder: "buy milk" });
  openDialog({ title: `Next time at: ${place.name}`, submit: "Remind me", body: [el("label", {}, "Remind me to", field)],
    run: async () => { notice(await say(`when I'm at ${place.name}, remind me to ${field.value.trim().replace(/^to /i, "")}`)); await places(); } });
}
function beThere(place) {
  const clock = el("input", { type: "time", required: true }), days = DAYS.map((d) => el("input", { type: "checkbox", "aria-label": d }));
  openDialog({ title: `Be there at: ${place.name}`, submit: "Remind me to leave", body: [el("label", {}, "When do you want to be there?", clock),
    el("p", { className: "hint" }, "Every week? Tick the days."), el("div", { className: "row" }, days.map((d, i) => el("label", {}, d, ` ${DAYS[i]}`)))],
    run: async () => { notice((await call("/api/places/say", { id: place.id, clock: clock.value, days: days.flatMap((d, i) => (d.checked ? [i] : [])) })).text); await places(); } });
}
$("park").onclick = () => attempt(async () => { notice((await call("/api/onthego/park", { phone })).text); await places(); });
$("gps").onchange = () => {
  location.href = link("gps", { on: $("gps").checked ? 1 : 0 });
  setTimeout(() => attempt(places), 2500);
};
$("save-place").onclick = () => {
  const field = el("input", { maxLength: 40, required: true, placeholder: "home, or Daphne's" });
  openDialog({ title: "Save this place", body: [el("label", {}, "What is it called?", field)],
    run: async () => { notice((await call("/api/places/save", { name: field.value, phone })).text); await places(); } });
};
$("link-place").onclick = () => {
  const from = el("input", { maxLength: 3000, required: true, autocomplete: "off", placeholder: "maps.app.goo.gl/..." });
  const field = el("input", { maxLength: 40, required: true, placeholder: "the studio, or Fame's house" });
  openDialog({ title: "Add from a map", submit: "Add", body: [el("p", { className: "hint" }, "In Google Maps, open the place, press Share and copy the link."), el("div", {}, el("label", {}, "The link", from)), el("div", {}, el("label", {}, "What is it called?", field))],
    run: async () => { notice((await call("/api/places/link", { link: from.value, name: field.value })).text); await places(); } });
};
document.querySelectorAll("[data-switch]").forEach((s) => { s.onchange = () => attempt(async () => { try { await call("/api/places/switch", { which: s.dataset.switch, on: s.checked }); } finally { await places(); } }); });

// ---- calls and the rest ---------------------------------------------------------------------------------------

async function calls() {
  const { people } = await call("/api/ringing");
  keyed($("people"), people, (p) => p.id, (p) => el("a", { className: "button wide", href: inApp ? link("dial", { to: p.id, name: p.name }) : "/phone" }, `Call ${p.name}`));
}
async function more() {
  const now = await onTheGo(), who = $("sos-who");
  $("remote-open").hidden = !now.computer && !now.tv;
  if (document.activeElement !== who) {
    keyed(who, [{ id: "", name: now.friends.length ? "Nobody" : "Add a friend on the Settings page first" }, ...now.friends], (f) => f.id, (f) => el("option", { value: f.id }, f.name));
    who.value = now.sos?.id || "";
  }
  const { state } = await call("/api/unlock");
  $("unlock").hidden = state === "none";
}
$("unlock").onclick = () => attempt(async () => notice((await call("/api/unlock", {})).text));

$("sos-who").onchange = () => attempt(async () => { notice((await call("/api/onthego/sos/who", { id: $("sos-who").value })).text); await more(); });

// ---- sending something to the computer --------------------------------------------------------------------------

$("send-file").onclick = () => $("any-file").click();
$("any-file").onchange = () => attempt(async () => {
  const [file] = $("any-file").files;
  $("any-file").value = "";
  if (!file) return;
  if (file.size > 20 << 20) throw new Error("That file is too big. The most is 20 MB.");
  notice(`Sending ${file.name}`);
  const data = await new Promise((done, failed) => { const reader = new FileReader(); reader.onload = () => done(reader.result.split(",")[1] || ""); reader.onerror = () => failed(new Error("I can't read that file.")); reader.readAsDataURL(file); });
  notice((await call("/api/onthego/file", { name: file.name, data })).text);
});
/** A link or some text, also from the phone's Share menu: the app calls this. */
window.sharedText = (text) => {
  const field = el("textarea", { rows: 4, value: text, maxLength: 5000 }), done = (what) => () => attempt(async () => {
    const { text: said } = await call("/api/onthego/share", { do: what, text: field.value });
    document.querySelector("dialog[open]")?.close();
    notice(said);
  });
  openDialog({ title: "Send to my computer", submit: "", cancel: "Close", body: [el("label", {}, "A link or some text", field),
    el("div", { className: "chips" }, button("Open the link", done("open")), button("Copy it there", done("copy")), button("Keep as a note", done("note")))] });
};
$("send-text").onclick = () => window.sharedText("");

// ---- the phone as a remote ---------------------------------------------------------------------------------------

async function remote() {
  const now = await onTheGo();
  $("for-computer").hidden = !now.computer;
  $("for-tv").hidden = !now.tv;
  $("no-remote").hidden = now.computer || now.tv;
  if (!now.computer || !now.tv) control(now.tv && !now.computer);
  if (!now.computer && !now.tv) $("computer").hidden = true;
}
function control(tv) {
  $("tv").hidden = !tv;
  $("computer").hidden = tv;
  $("for-tv").setAttribute("aria-pressed", tv);
  $("for-computer").setAttribute("aria-pressed", !tv);
}
$("for-tv").onclick = () => control(true);
$("for-computer").onclick = () => control(false);
const press = (what) => attempt(async () => { await call("/api/onthego/remote", what); });
document.querySelectorAll("[data-key]").forEach((b) => { b.onclick = () => press(b.closest("[data-to]").dataset.to === "tv" ? { to: "tv", key: b.dataset.key } : { do: "key", key: b.dataset.key }); });
$("left-click").onclick = () => press({ do: "click" });
$("right-click").onclick = () => press({ do: "click", button: "right" });
$("typing").onsubmit = (event) => {
  event.preventDefault();
  const text = $("letters").value;
  if (text) press({ do: "text", text }).then((worked) => { if (worked) $("letters").value = ""; });
};
// The finger is faster than the network, so one message at a time takes along everything since the last.
const fingers = new Map(), owed = { x: 0, y: 0, scroll: 0 };
let moving = false, tapped = null;
async function moveOn() {
  if (moving) return;
  moving = true;
  try {
    while (Math.abs(owed.x) + Math.abs(owed.y) >= 1 || Math.abs(owed.scroll) >= 8) {
      const x = Math.trunc(owed.x), y = Math.trunc(owed.y), scroll = Math.trunc(owed.scroll);
      owed.x -= x; owed.y -= y; owed.scroll -= scroll;
      if (x || y) await call("/api/onthego/remote", { do: "move", x, y });
      if (scroll) await call("/api/onthego/remote", { do: "scroll", y: scroll });
      if (!x && !y && !scroll) break;
    }
  } catch (error) {
    owed.x = owed.y = owed.scroll = 0;
    notice(error.message);
  } finally {
    moving = false;
  }
}
$("pad").onpointerdown = (event) => {
  $("pad").setPointerCapture(event.pointerId);
  fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  tapped = fingers.size === 1 ? { at: event.timeStamp, far: 0 } : null;
};
$("pad").onpointermove = (event) => {
  const last = fingers.get(event.pointerId);
  if (!last) return;
  const x = event.clientX - last.x, y = event.clientY - last.y, far = Math.hypot(x, y);
  fingers.set(event.pointerId, { x: event.clientX, y: event.clientY });
  if (tapped) tapped.far += far;
  if (fingers.size > 1) owed.scroll += y * 2;                    // each of two fingers counts, so this is four for one
  else { const speed = 1.4 + Math.min(far, 24) / 8; owed.x += x * speed; owed.y += y * speed; }
  moveOn();
};
$("pad").onpointerup = $("pad").onpointercancel = (event) => {
  fingers.delete(event.pointerId);
  if (event.type === "pointerup" && tapped && tapped.far < 8 && event.timeStamp - tapped.at < 260) press({ do: "click" });
  tapped = null;
};

const TABS = { home, places, photos, calls, more, remote };
const tab = () => { const name = location.hash.slice(1); return name in TABS ? name : "home"; };
const refresh = () => (tab() === "home" ? home() : attempt(TABS[tab()]));
function open_() {
  for (const name in TABS) $(`tab-${name}`).hidden = name !== tab();
  document.querySelectorAll("#tabs a").forEach((a) => (a.hash.slice(1) === (tab() === "remote" ? "more" : tab()) ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  scrollTo(0, 0);
  if (location.hash === "#photo") openCamera();
  refresh();
}
addEventListener("hashchange", open_);
document.addEventListener("visibilitychange", () => { if (document.hidden) stopCamera(); else if (!$("camera").hidden && !picture) openCamera(); else refresh(); });
setInterval(() => { if (!document.hidden && $("camera").hidden && !busy()) refresh(); }, 5000);
open_();
attempt(onTheGo);          // is there somebody for an SOS?
$("widgets").hidden = !(inApp && android);
if (inApp && android) attempt(async () => {
  const { apk, app } = await call("/api/ringing");
  $("newer").hidden = !(apk && Number(/CheddarApp\/(\d+)/.exec(navigator.userAgent)[1]) < app);
});
