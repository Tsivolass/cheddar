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
    return setText($("home-line"), "I can't reach Cheddar");
  }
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
  attempt(async () => { try { answer(await say(words)); } catch (error) { answer(""); throw error; } });
};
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

async function places() {
  const { phones, places: rows, plans, switches, home: known } = await call("/api/places");
  const mine = phones.find((p) => p.id === phone);
  $("gps-row").hidden = !inApp;
  $("gps-hint").hidden = inApp;
  $("gps").checked = Boolean(mine?.gps);
  $("save-place").hidden = !mine?.gps;
  $("no-places").hidden = rows.length > 0;
  document.querySelectorAll("[data-switch]").forEach((s) => { s.checked = switches[s.dataset.switch]; s.disabled = !known; });
  keyed($("plans"), plans, (p) => `${p.id} ${p.leave}`, (p) => el("div", { className: "card plan" }, el("span", {}, `Leave ${p.leave}`, el("br"), el("span", { className: "hint" }, `${p.to} at ${p.at}${p.again ? ", every week" : ""}`)),
    button("Cancel", () => attempt(async () => { await call("/api/places/plan/remove", { id: p.id }); await places(); }))));
  keyed($("places"), rows, (p) => `${p.id} ${p.takes}`, (p) => el("div", { className: "card place" }, el("h3", {}, p.name), el("span", { className: "hint" }, p.takes),
    el("div", { className: "row" }, button("Going there", () => attempt(async () => { notice((await call("/api/places/say", { id: p.id })).text); })), button("Be there at", () => beThere(p)),
      button("Forget", () => confirmFirst(`Forget ${p.name}?`, "Its trips go too.", "Forget it", async () => { await call("/api/places/remove", { id: p.id }); await places(); }), { className: "danger" }))));
}
function beThere(place) {
  const clock = el("input", { type: "time", required: true }), days = DAYS.map((d) => el("input", { type: "checkbox", "aria-label": d }));
  openDialog({ title: `Be there at: ${place.name}`, submit: "Remind me to leave", body: [el("label", {}, "When do you want to be there?", clock),
    el("p", { className: "hint" }, "Every week? Tick the days."), el("div", { className: "row" }, days.map((d, i) => el("label", {}, d, ` ${DAYS[i]}`)))],
    run: async () => { notice((await call("/api/places/say", { id: place.id, clock: clock.value, days: days.flatMap((d, i) => (d.checked ? [i] : [])) })).text); await places(); } });
}
$("gps").onchange = () => {
  location.href = link("gps", { on: $("gps").checked ? 1 : 0 });
  setTimeout(() => attempt(places), 2500);
};
$("save-place").onclick = () => {
  const field = el("input", { maxLength: 40, required: true, placeholder: "home, or Daphne's" });
  openDialog({ title: "Save this place", body: [el("label", {}, "What is it called?", field)],
    run: async () => { notice((await call("/api/places/save", { name: field.value, phone })).text); await places(); } });
};
document.querySelectorAll("[data-switch]").forEach((s) => { s.onchange = () => attempt(async () => { try { await call("/api/places/switch", { which: s.dataset.switch, on: s.checked }); } finally { await places(); } }); });

// ---- calls and the rest ---------------------------------------------------------------------------------------

async function calls() {
  const { people } = await call("/api/ringing");
  keyed($("people"), people, (p) => p.id, (p) => el("a", { className: "button wide", href: inApp ? link("dial", { to: p.id, name: p.name }) : "/phone" }, `Call ${p.name}`));
}
async function more() {
  const { state } = await call("/api/unlock");
  $("unlock").hidden = state === "none";
}
$("unlock").onclick = () => attempt(async () => notice((await call("/api/unlock", {})).text));

const TABS = { home, places, photos, calls, more };
const tab = () => { const name = location.hash.slice(1); return name in TABS ? name : "home"; };
const refresh = () => (tab() === "home" ? home() : attempt(TABS[tab()]));
function open_() {
  for (const name in TABS) $(`tab-${name}`).hidden = name !== tab();
  document.querySelectorAll("#tabs a").forEach((a) => (a.hash.slice(1) === tab() ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current")));
  scrollTo(0, 0);
  if (location.hash === "#photo") openCamera();
  refresh();
}
addEventListener("hashchange", open_);
document.addEventListener("visibilitychange", () => { if (document.hidden) stopCamera(); else if (!$("camera").hidden && !picture) openCamera(); else refresh(); });
setInterval(() => { if (!document.hidden && $("camera").hidden && !busy()) refresh(); }, 5000);
open_();
$("widgets").hidden = !(inApp && android);
if (inApp && android) attempt(async () => {
  const { apk, app } = await call("/api/ringing");
  $("newer").hidden = !(apk && Number(/CheddarApp\/(\d+)/.exec(navigator.userAgent)[1]) < app);
});
