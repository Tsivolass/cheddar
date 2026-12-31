"use strict";
let settings = null;

const SHARES = [
  ["home", "Who is home", (name) => `${name} can ask how many people are in view, the names of the people I know, and when someone was last seen.`],
  ["things", "Where things are", (name) => `${name} can ask where a thing is by naming it. Things you marked as private are never told.`],
  ["calls", "Call you, and speak out loud here", (name) => `${name} can call this Cheddar, with voice or video, and send you a message that I say out loud. They hear and see nothing until you answer. At night only the message is kept.`],
  ["together", "Do things together", (name) => `You both see one shared board, can watch the same film at the same time, and plan a game night. ${name} learns on which evenings you're free, never why not.`],
  ["training", "What things look like", (name) => `${name}'s Cheddar gets the names you taught yours, and for each picture only the part inside the box you drew, never the room. Faces in it are hidden, and private things are left out.`],
  ["faces", "Know the same faces", (name) => `Your Cheddars recognise the same people: the looks at a face that ${name}'s learned count here too, and yours there. It needs this switch on both sides. Only numbers are sent, never a picture. Leave somebody out under People I know. Only do this with somebody you trust: it counts for your owner's face too.`],
  ["control", "Play and open things here", (name) => `${name} can open programs and well-known sites on this computer, play videos and music, change the volume and show a message. Never your files. I say it out loud here each time.`],
  ["power", "Turn this computer off and on", (name) => `${name} can also lock it, put it to sleep, restart it, turn it off, wake it, and close programs. Whoever sits here has 15 seconds to stop it.`],
];
const TAKES = [
  ["learn", "Learn from it what things look like", (name) => `Yours then recognises what ${name} taught theirs, if they share it. Their wallet is called "${name}'s wallet". Switch it off and all of it is deleted here.`],
  ["own", "This is another computer of mine", () => "The same names then mean the same things: a wallet there is this wallet."],
];

async function reload() {
  try {
    settings = await call("/api/settings");
  } catch (error) {
    if (settings) notice(error.message);
    else setText($("loading"), error.message);
    return;
  }
  const first = $("settings").hidden;
  $("loading").hidden = true;
  $("settings").hidden = false;
  show();
  if (first && location.hash) document.querySelector(location.hash)?.scrollIntoView();
}

/** Do something, then show how things are now, whether it worked or not. */
const change = async (path, data) => {
  const worked = await attempt(() => call(path, data));
  await reload();
  return worked;
};

function show() {
  const { faces, friends, rooms, cameras } = settings;
  $("no-cameras").hidden = cameras.length > 0;
  $("camera-add").hidden = $("camera-this").hidden = !settings.can_add;
  keyed($("camera-list"), cameras, (c) => c.name, (c) => {
    const node = el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), button("Edit", () => editCamera(node.item)),
      button("Remove", async () => {
        if (await confirmFirst(`Remove ${c.name}?`, "I stop watching through it. What I remember stays.", "Remove", () => call("/api/camera/remove", { camera: c.name }))) reload();
      }, { className: "danger", "aria-label": `Remove ${c.name}` }));
    return node;
  }, (node, c) => {
    setText(node.firstChild.firstChild, sentence(c.name));
    setText(node.firstChild.lastChild, `In the ${c.room}. ${sentence(c.status)}${/[.!?]$/.test(c.status) ? "" : "."}${c.source ? ` Camera: ${c.source}` : ""}`);
  });
  $("phones-off").hidden = Boolean(settings.url);
  $("phones-on").hidden = !settings.url;
  if (settings.url) setSource($("phones-code"), "/phones.png?" + encodeURIComponent(settings.address));
  $("faces-wait").hidden = settings.faces_ready;
  $("face-go").disabled = !settings.faces_ready;
  $("no-faces").hidden = faces.length > 0;
  keyed($("face-list"), faces, (f) => f.name, (f) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
    el("label", { className: "switch" }, el("input", { type: "checkbox", onchange: (e) => giveBypass(f.name, e.target) }), el("span", {}, "Counts as my owner")),
    el("label", { className: "switch" }, el("input", { type: "checkbox", onchange: (e) => change("/api/face/share", { name: f.name, on: e.target.checked }).then(reload) }), el("span", {}, "Shared with my other Cheddars")),
    button("Forget", async () => {
      if (await confirmFirst(`Forget ${sentence(f.name)}'s face?`, "I'll call them someone I don't know again, also in what I remember of past visits.", "Forget it",
        () => call("/api/face/forget", { name: f.name }))) reload();
    }, { className: "danger", "aria-label": `Forget the face of ${f.name}` })), (node, f) => {
    setText(node.firstChild.firstChild, sentence(f.name));
    setText(node.firstChild.lastChild, count(f.looks, "look") + (f.from.length ? `, ${f.looks - f.own} of them from ${f.from.join(" and ")}` : "") + (f.looks < 3 ? ". One or two more help." : "") + (f.name === settings.owner ? ". My owner" : f.until ? `. Counts as my owner until ${f.until}` : ""));
    node.children[1].hidden = f.name === settings.owner;
    node.children[1].firstChild.checked = f.bypass;
    node.children[2].hidden = !settings.friends.friends.some((other) => other.share.faces);
    node.children[2].firstChild.checked = f.shared;
  });
  const names = rooms.map((r) => (typeof r === "string" ? r : r.name)), room = $("face-room").value;
  keyed($("face-room"), names, (r) => r, (r) => el("option", { value: r }, sentence(r)));
  if (names.includes(room)) $("face-room").value = room;
  $("face-room").hidden = $("face-room-label").hidden = names.length < 2;

  keyed($("owner"), [{ name: "" }, ...faces], (f) => f.name, (f) => el("option", { value: f.name }, f.name ? sentence(f.name) : "Not chosen yet"));
  $("owner").value = settings.owner;
  $("voice-enough").checked = settings.voice_enough;
  if (document.activeElement !== $("asking-limit")) $("asking-limit").value = settings.asking.limit;
  setText($("asking-now"), settings.asking.ready ? `Asked today: ${settings.asking.today}.` : "I can't ask Claude right now. I have no key for it, or I'm set not to send pictures.");
  const claude = settings.claude;
  $("claude").hidden = !claude;
  if (claude) {
    $("claude-has").hidden = !claude.key;
    const spent = `I've spent about $${claude.spent.toFixed(2)} of $${claude.budget} this month.`;
    setText($("claude-now"), claude.key ? `I use the key that ends in ${claude.key}. ${spent}` : claude.ready ? `I use the login of this computer. ${spent}` : "No key yet.");
  }
  $("guard").checked = settings.guard;
  showManner();
  showAlerts();

  $("friends-on").checked = friends.on;
  $("friends-body").hidden = !friends.on;
  setText($("friends-text"), friends.on ? friends.text : "Off. Nobody can ask anything.");
  $("invite").disabled = $("accept").disabled = !friends.listening;
  $("no-friends").hidden = friends.friends.length > 0;
  keyed($("friend-list"), friends.friends, (f) => f.id, makeFriend, fillFriend);
  $("no-asked").hidden = friends.asked.length > 0;
  $("asked").replaceChildren(...friends.asked.map((a) => el("li", {}, el("div", {},
    el("span", {}, `${a.friend} asked ${a.what}`), el("span", { className: "hint" }, `${sentence(a.when)}. ${a.answered ? "I answered." : "I didn't answer."}`)))));

  showUpdate();
  $("about").replaceChildren(...[["Version", settings.version], ["Everything is kept in", settings.folder],
    ["Rooms", names.map(sentence).join(", ") || "None"],
  ]
    .flatMap(([term, words]) => [el("dt", {}, term), el("dd", {}, words)]));
}

// ---- new versions, and this computer ------------------------------------------------------

function showUpdate() {
  const u = settings.update;
  $("update").hidden = $("computer").hidden = !u;
  if (!u) return;
  const problem = u.why_not || u.problem;
  setText($("update-now"), u.found ? `Version ${u.found.version} is out. You have ${settings.version}.`
    : `This is version ${settings.version}. ${problem || (u.checked ? `It was the newest when I looked ${u.checked}.` : "I haven't looked for a newer one yet.")}`);
  $("update-notes").hidden = !u.found?.notes;
  setText($("update-new"), u.found?.notes || "");
  $("update-go").hidden = !u.found || Boolean(u.why_not);
  $("update-check").hidden = Boolean(u.why_not);
  $("update-auto").checked = u.auto;
  $("update-auto").disabled = Boolean(u.why_not);
  if (!$("update-result").textContent) setText($("update-result"), u.news);
  $("autostart").checked = u.autostart;
  $("card").hidden = !u.card && !u.card_used;
  setText($("card-now"), u.card_used ? "I use the graphics card, with the more accurate detector." : `There is a ${u.card} in here. With it I recognise more. Setting it up downloads about 1.3 GB, and I'm away for some minutes.`);
  setText($("card-go"), u.card_used ? "Use the processor again" : "Use the graphics card");
}

/** Do something that restarts Cheddar, and open the page again when it is back. */
async function restarting(button, result, path, data = {}) {
  const boot = settings.boot;
  button.disabled = true;
  setText(result, "One moment");
  try {
    const { text } = await call(path, data);
    setText(result, text);
  } catch (error) {
    setText(result, error.message);
    button.disabled = false;
    return;
  }
  const began = Date.now(), wait = setInterval(async () => {
    try {
      const now = await call("/api/settings");
      if (now.boot !== boot) location.reload();
      else if (Date.now() - began > 60000) {  // it had nothing to do after all
        clearInterval(wait);
        button.disabled = false;
      }
    } catch { /* still away */ }
  }, 2000);
}

$("update-go").onclick = () => restarting($("update-go"), $("update-result"), "/api/update");
$("update-check").onclick = async () => {
  $("update-check").disabled = true;
  setText($("update-result"), "Looking");
  await change("/api/update/check", {});
  setText($("update-result"), settings.update.problem ? "" : settings.update.found ? "" : "You have the newest version.");
  $("update-check").disabled = false;
};
$("update-auto").onchange = () => change("/api/update/auto", { on: $("update-auto").checked });
$("card-go").onclick = () => restarting($("card-go"), $("computer-result"), "/api/gpu", { on: !settings.update.card_used });
$("autostart").onchange = async () => {
  try {
    setText($("computer-result"), (await call("/api/autostart", { on: $("autostart").checked })).text);
  } catch (error) {
    setText($("computer-result"), error.message);
  }
  reload();
};

// ---- alerts ------------------------------------------------------------------------------

const ALERTS = [["guard", "Someone I don't know comes in"], ["left", "You left without a thing you want to be reminded of"], ["rules", "What your own rules and reminders send"], ["done", "A download, a render or a build is done"]];
const bytes = (words) => Uint8Array.from(atob(words.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const letters = (buffer) => btoa(String.fromCharCode(...new Uint8Array(buffer))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const iphone = /iPhone|iPad/.test(navigator.userAgent) || navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1;

function showAlerts() {
  const cannot = !window.isSecureContext ? "To get alerts on a phone, open this page on the phone first. See Phones above."
    : "PushManager" in window && "serviceWorker" in navigator ? ""
    : iphone ? "On an iPhone, press Share, then Add to Home Screen, and open Cheddar from there. Then come back to this page." : "This browser can't receive alerts. Try Chrome, Edge or Firefox.";
  $("alerts-cannot").hidden = !cannot;
  setText($("alerts-cannot"), cannot);
  $("alerts-here").disabled = Boolean(cannot);
  keyed($("alert-list"), settings.alerts.phones, (p) => p.id, (p) => {
    const switches = ALERTS.map(([key, title]) => el("label", { className: "switch" },
      el("input", { type: "checkbox", onchange: (event) => change("/api/alerts/choose", { id: p.id, [key]: event.target.checked }) }), el("span", {}, title)));
    return el("li", { className: "friend" }, el("div", { className: "row" }, el("h3"), el("span", { className: "hint" }),
      button("Send a test", async () => {
        try {
          setText($("alerts-result"), (await call("/api/alerts/test", { id: p.id })).text);
        } catch (error) {
          setText($("alerts-result"), error.message);
        }
        reload();
      }), button("Remove", () => change("/api/alerts/remove", { id: p.id }), { className: "danger", "aria-label": `Remove ${p.name}` })), ...switches);
  }, (node, p) => {
    setText(node.querySelector("h3"), sentence(p.name));
    setText(node.querySelector(".hint"), `since ${p.since}`);
    ALERTS.forEach(([key], i) => { node.querySelectorAll("input")[i].checked = p[key]; });
  });
}

$("alerts-here").onclick = async () => {
  $("alerts-here").disabled = true;
  setText($("alerts-result"), "Asking this browser");
  try {
    if (await Notification.requestPermission() !== "granted") throw new Error("This browser isn't allowed to show messages. Allow notifications for this page, then try again.");
    await navigator.serviceWorker.register("/sw.js");
    const worker = await navigator.serviceWorker.ready, key = bytes(settings.alerts.key);
    let place = await worker.pushManager.getSubscription();
    if (place && letters(place.options.applicationServerKey) !== settings.alerts.key) {  // from another Cheddar, or from before a restore
      await place.unsubscribe();
      place = null;
    }
    place ||= await worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
    const { id } = await call("/api/alerts/add", { endpoint: place.endpoint, key: letters(place.getKey("p256dh")), secret: letters(place.getKey("auth")),
      name: (JSON.parse(localStorage.getItem("camera") || "{}").name) || (iphone ? "iphone" : /Android/.test(navigator.userAgent) ? "android phone" : "computer") });
    setText($("alerts-result"), (await call("/api/alerts/test", { id })).text);
  } catch (error) {
    setText($("alerts-result"), error.name === "AbortError" ? "This browser couldn't reach its message service. Is it online?" : error.message);
  }
  reload();
};

// ---- how it sounds and behaves, and the calendar ------------------------------------------------

const STYLES = { butler: "Polite, like a butler", friendly: "Friendly, like a good friend", dry: "Dry humour", cheeky: "Cheeky" };
function showManner() {
  const m = settings.manner, calendar = m.calendar;
  keyed($("style"), m.styles, (s) => s, (s) => el("option", { value: s }, STYLES[s] || s));
  keyed($("sound"), [...Array(10).keys()], (n) => n, (n) => el("option", { value: n }, `Voice ${n + 1}`));
  $("style").value = m.style;
  $("sound").value = m.voice;
  $("language").value = m.language;
  $("greek").hidden = m.language !== "el";
  $("gestures").checked = m.gestures;
  $("gaming").checked = m.gaming;
  setText($("gaming-now"), m.playing ? "Gaming mode is on right now." : "");
  $("calendar").hidden = !calendar;
  if (!calendar) return;
  setText($("calendar-now"), calendar.on ? calendar.problem || "Connected. I look at it every fifteen minutes." : "Not connected.");
  $("calendar-off").hidden = !calendar.on;
  if (document.activeElement !== $("travel")) $("travel").value = calendar.travel;
}
$("style").onchange = () => change("/api/manner", { style: $("style").value });
$("sound").onchange = () => change("/api/manner", { voice: Number($("sound").value) });
$("language").onchange = () => change("/api/manner", { language: $("language").value });
$("gestures").onchange = () => change("/api/manner", { gestures: $("gestures").checked });
$("gaming").onchange = () => change("/api/manner", { gaming: $("gaming").checked });
$("travel").onchange = () => change("/api/calendar/travel", { minutes: Math.round(Number($("travel").value)) });
$("calendar-form").onsubmit = async (event) => {
  event.preventDefault();
  if (await change("/api/calendar", { address: $("calendar-address").value.trim() })) $("calendar-address").value = "";
};
$("calendar-off").onclick = async () => {
  if (await confirmFirst("Disconnect the calendar?", "I forget its address. The calendar itself stays as it is.", "Disconnect", () => call("/api/calendar", { address: "" }))) reload();
};

// ---- cameras ---------------------------------------------------------------------------

const placeFields = (name, room) => {
  const names = el("input", { id: "camera-name", maxLength: 60, autocomplete: "off", value: name, placeholder: "desk camera" });
  const places = el("input", { id: "camera-room", maxLength: 60, required: true, autocomplete: "off", list: "camera-rooms", value: room });
  return { read: () => ({ name: names.value.trim(), room: places.value.trim() }),
    nodes: [el("label", { htmlFor: "camera-name" }, "Call it"), names, el("label", { htmlFor: "camera-room" }, "Room"), places,
      el("datalist", { id: "camera-rooms" }, settings.rooms.map((value) => el("option", { value })))] };
};

async function editCamera(c) {
  const place = placeFields(c.name, c.room);
  if (await openDialog({ title: `Edit ${c.name}`, body: [el("div", { className: "fields" }, place.nodes)],
    run: () => call("/api/camera/change", { camera: c.name, ...place.read() }) })) reload();
}

$("camera-add").onclick = async () => {
  const list = el("select", { id: "camera-source" }, el("option", { value: "" }, "Looking for cameras"));
  const address = el("input", { id: "camera-address", maxLength: 300, autocomplete: "off", placeholder: "rtsp://192.168.1.20/stream" });
  const place = placeFields("", settings.rooms[0] || "bedroom");
  const only = () => { address.hidden = other.hidden = list.value !== "address"; };
  const other = el("label", { htmlFor: "camera-address" }, "Its address");
  list.onchange = only;
  only();
  call("/api/devices").then(({ cameras }) => {
    list.replaceChildren(...cameras.map((c) => el("option", { value: "is:" + c.source, disabled: c.used }, c.name + (c.used ? " (in use)" : ""))),
      el("option", { value: "address" }, cameras.length ? "Another one, by its address" : "None on this computer. One with an address"));
    const free = [...list.options].find((o) => !o.disabled);
    list.value = free.value;
    only();
  }, (error) => notice(error.message));
  if (await openDialog({ title: "Add a camera", submit: "Add", body: [el("div", { className: "fields" },
    el("label", { htmlFor: "camera-source" }, "Camera"), list, other, address, place.nodes),
    el("p", { className: "hint" }, "For a phone, use Phones on this page instead.")],
    run: async () => {
      const source = list.value === "address" ? address.value.trim() : list.value.slice(3);
      if (!source) throw new Error("Choose a camera first.");
      await call("/api/camera/add", { source, ...place.read() });
    } })) { reload(); setTimeout(reload, 3000); }
};

// ---- phones -------------------------------------------------------------------------------

const openPhones = async (event) => {
  event.target.disabled = true;
  setText($("phones-result"), "Asking Tailscale. This can take half a minute.");
  try {
    await call("/api/phones", {});
    setText($("phones-result"), "Ready.");
  } catch (error) {
    // It may name a page of Tailscale's to open. Only an address there becomes a link.
    const [, before, link, rest] = error.message.match(/^(.*?)(https:\/\/(?:login\.)?tailscale\.com\/[\w\/?=&.-]*\w)(.*)$/) || [null, error.message, "", ""];
    $("phones-result").replaceChildren(before, ...(link ? [el("a", { href: link, target: "_blank", rel: "noreferrer" }, link)] : []), rest);
  }
  event.target.disabled = false;
  reload();
};
$("phones-go").onclick = $("phones-again").onclick = openPhones;
$("phones-copy").onclick = async () => {
  try {
    await navigator.clipboard.writeText(settings.url);
    setText($("phones-result"), "Copied. Send it only to yourself.");
  } catch {
    setText($("phones-result"), settings.url);
  }
};

// ---- this computer's microphone ----------------------------------------------------------------

async function showConversation() {
  const { on, window: seen } = await call("/api/conversation");
  $("conversation").checked = on;
  $("window-pictures").checked = seen;
}
$("conversation").onchange = () => attempt(() => call("/api/conversation", { on: $("conversation").checked })).then(showConversation);
$("window-pictures").onchange = () => attempt(() => call("/api/conversation", { window: $("window-pictures").checked })).then(showConversation);

async function showMicrophones() {
  attempt(showConversation);
  let found;
  try {
    found = await call("/api/devices");
  } catch (error) {
    return setText($("hearing-now"), error.message);
  }
  const { microphones, microphone } = found;
  setText($("hearing-now"), microphone ? `I'm listening on ${microphone}.` : microphones.length ? "I'm not listening on this computer." : "This computer has no microphone I can use.");
  $("mics").replaceChildren(...[...new Set(microphones.map((m) => m.name))].map((name) =>
    el("option", { value: name }, name + (microphones.some((m) => m.name === name && m.usual) ? " (the usual one)" : ""))), el("option", { value: "off" }, "None: don't listen here"));
  if (microphone && microphones.some((m) => m.name === microphone)) $("mics").value = microphone;
  $("level-row").hidden = !microphone;
}
$("mics-go").onclick = async () => {
  $("mics-go").disabled = true;
  setText($("hearing-result"), "Trying it");
  try {
    setText($("hearing-result"), (await call("/api/microphone", $("mics").value === "off" ? { off: true } : { name: $("mics").value })).text);
  } catch (error) {
    setText($("hearing-result"), error.message);
  }
  $("mics-go").disabled = false;
  showMicrophones();
};
setInterval(async () => {
  if (document.hidden || $("level-row").hidden) return;
  try {
    const { voice } = await call("/api/state?after=999999999");
    $("level").firstElementChild.style.transform = `scaleX(${voice ? Math.max(0, Math.min(1, voice.level || 0)) : 0})`;
    if (voice && voice.heard) setText($("heard"), `I heard "${voice.heard}".`);
  } catch { /* the next try may work */ }
}, 500);
showMicrophones();

// ---- faces ---------------------------------------------------------------------------

$("face-mine").onchange = () => {
  $("face-agreed-row").hidden = $("face-mine").checked;
  $("face-agreed").required = !$("face-mine").checked;
};
$("face-name").oninput = () => {  // somebody else, so ask again
  $("face-mine").checked = $("face-agreed").checked = false;
  $("face-mine").onchange();
};
$("face-form").onsubmit = async (event) => {
  event.preventDefault();
  $("face-go").disabled = true;
  setText($("face-result"), "Looking");
  try {
    const answer = await call("/api/face/learn", { name: $("face-name").value.trim(), agreed: true, mine: $("face-mine").checked, room: $("face-room").value || undefined });
    setText($("face-result"), answer.text);
  } catch (error) {
    setText($("face-result"), error.message);
  }
  $("face-go").disabled = false;
  reload();
};

// ---- switches ----------------------------------------------------------------------------

/** Somebody whose face counts as the owner's too: for good, or for a while. */
async function giveBypass(name, box) {
  if (!box.checked) return change("/api/face/bypass", { name, on: false });
  const long = el("select", { id: "bypass-long" }, ...[["0", "Until I take it away"], ["3", "For 3 hours"], ["24", "For a day"], ["168", "For a week"]].map(([value, words]) => el("option", { value }, words)));
  box.checked = await openDialog({ title: `Let ${sentence(name)} count as my owner?`, submit: "Allow", cancel: "Cancel",
    body: [el("p", {}, `When I see ${sentence(name)}'s face, they may do what only you may: turn off your computers, close programs and open your files.`),
      el("div", { className: "fields" }, el("label", { htmlFor: "bypass-long" }, "How long"), long)],
    run: () => call("/api/face/bypass", { name, on: true, hours: Number(long.value) }) }) === true;
  reload();
}

$("owner").onchange = () => change("/api/owner", { name: $("owner").value });
$("voice-enough").onchange = () => change("/api/owner/voice", { on: $("voice-enough").checked });
$("asking-form").onsubmit = (event) => { event.preventDefault(); change("/api/asking", { limit: Math.round(Number($("asking-limit").value)) }); };
async function claudeKey(key) {
  $("claude-go").disabled = $("claude-remove").disabled = true;
  setText($("claude-result"), key ? "Trying it" : "");
  try {
    setText($("claude-result"), (await call("/api/claude/key", { key })).text);
    $("claude-key").value = "";
  } catch (error) {
    setText($("claude-result"), error.message);
  }
  $("claude-go").disabled = $("claude-remove").disabled = false;
  reload();
}
$("claude-form").onsubmit = (event) => { event.preventDefault(); claudeKey($("claude-key").value.trim()); };
$("claude-link").append(el("a", { href: "https://platform.claude.com/keys/api-keys", target: "_blank", rel: "noreferrer" }, "Anthropic's page for keys"));
$("claude-remove").onclick = () => claudeKey("");
$("guard").onchange = () => change("/api/guard", { on: $("guard").checked });
$("friends-on").onchange = () => change("/api/friends/on", { on: $("friends-on").checked });
$("backup").onclick = async () => {
  $("backup").disabled = true;
  setText($("backup-result"), "Saving a copy");
  try {
    setText($("backup-result"), (await call("/api/backup", {})).text);
  } catch (error) {
    setText($("backup-result"), error.message);
  }
  $("backup").disabled = false;
};

// ---- friends -------------------------------------------------------------------------------

function makeFriend(f) {
  const result = el("p", { className: "answer", role: "status" });
  const ask = async (question) => {
    setText(result, "Asking");
    try {
      setText(result, (await call("/api/friends/ask", { friend: f.id, ...question })).text);
    } catch (error) {
      setText(result, error.message);
    }
  };
  const thing = el("input", { maxLength: 60, required: true, autocomplete: "off", placeholder: "drill" });
  const form = el("form", { className: "row" }, button("Who is home?", () => ask({ ask: "home" })),
    el("label", { className: "grow" }, el("span", {}, "Where is"), thing), el("button", { type: "submit" }, "Ask"));
  form.onsubmit = (event) => { event.preventDefault(); ask({ ask: "thing", name: thing.value.trim() }); };
  const toggle = ([key, title]) => el("div", {}, el("label", { className: "switch" }, el("input", { type: "checkbox",
    onchange: async (event) => {
      await change("/api/friends/share", { friend: f.id, [key]: event.target.checked });
      if (key === "learn" || key === "own" || key === "faces") setTimeout(reload, 4000);
    } }), el("span", {}, title)), el("p", { className: "hint under" }));
  const node = el("li", { className: "friend" }, el("div", { className: "row" }, el("h3"), el("span", { className: "hint" }),
    button("Remove", async () => {
      if (await confirmFirst(`Remove ${f.name}?`, "Your Cheddars stop answering each other at once, and what yours learned from theirs is deleted. You need a new code to connect again.", "Remove",
        () => call("/api/friends/remove", { friend: f.id }))) reload();
    }, { className: "danger", "aria-label": `Remove ${f.name}` })),
  el("p", { className: "legend" }), ...SHARES.map(toggle), el("p", { className: "legend" }), ...TAKES.map(toggle),
  el("p", { className: "hint under faces-said", role: "status", hidden: true }),
  el("div", { className: "row under", hidden: true }, el("span", { className: "lesson", role: "status" }), button("Learn now", async () => {
    await change("/api/friends/learn", { friend: f.id });
    setTimeout(reload, 4000);
  }, { className: "small" })), form, el("div", { className: "row" }, el("span", { className: "computer" }), button("Rename", async () => {
    const input = el("input", { id: "friend-computer", maxLength: 30, required: true, autocomplete: "off", value: node.item.called });
    if (await openDialog({ title: "What do you call that computer?", body: [el("div", { className: "fields" }, el("label", { htmlFor: "friend-computer" }, "Name"), input)],
      run: () => call("/api/friends/share", { friend: f.id, called: input.value.trim() }) })) reload();
  }, { className: "small" })), result);
  return node;
}

function fillFriend(node, f) {
  setText(node.querySelector("h3"), f.name);
  setText(node.querySelector(".hint"), `connected ${f.since}`);
  const [mine, theirs] = node.querySelectorAll(".legend");
  setText(mine, `What ${f.name} may ask you`);
  setText(theirs, `What yours does with ${f.name}'s`);
  [...SHARES, ...TAKES].forEach(([key, , words], i) => {
    node.querySelectorAll("input[type=checkbox]")[i].checked = key in f.share ? f.share[key] : f[key];
    setText(node.querySelectorAll("p.under")[i], words(f.name));
  });
  setText(node.querySelector(".computer"), `I call that computer ${/'s /.test(f.called) ? f.called : the(f.called)}.`);
  const said = node.querySelector(".faces-said");
  said.hidden = !f.share.faces;
  setText(said, `Faces: ${f.faces_said || "I'll look for news every ten minutes."}`);
  const lesson = node.querySelector(".lesson");
  lesson.parentElement.hidden = !f.learn;
  setText(lesson, f.lesson || "I'll look for news every ten minutes.");
}

const yourName = () => el("input", { id: "your-name", maxLength: 30, required: true, autocomplete: "off", value: localStorage.getItem("name") || "" });

$("invite").onclick = async () => {
  const name = yourName();
  let invite = null;
  const made = await openDialog({ title: "Invite a friend", submit: "Make a code", body: [
    el("div", { className: "fields" }, el("label", { htmlFor: "your-name" }, "Your name"), name),
    el("p", { className: "hint" }, "Your friend sees this name. They need Cheddar and Tailscale running too.")],
    run: async () => {
      invite = await call("/api/friends/invite", { name: name.value.trim() });
      localStorage.setItem("name", name.value.trim());
    } });
  if (!made) return;
  const code = el("textarea", { readOnly: true, rows: 3, value: invite.code, "aria-label": "Code", onfocus: () => code.select() });
  const copied = el("span", { className: "hint", role: "status" });
  await openDialog({ title: "Send this code to your friend", submit: null, cancel: "Done", body: [code,
    el("div", { className: "row" }, button("Copy", async () => {
      code.select();
      try {
        await navigator.clipboard.writeText(invite.code);
        setText(copied, "Copied");
      } catch {
        setText(copied, "Press Ctrl and C to copy it");
      }
    }), copied),
    el("p", {}, `It works once, for ${invite.minutes} minutes. Your friend opens Settings, Friends, Enter a code. Until you switch something on here, they can't ask you anything.`)] });
  reload();
};

$("accept").onclick = async () => {
  const name = yourName(), code = el("textarea", { id: "their-code", rows: 3, required: true, autocomplete: "off" });
  if (await openDialog({ title: "Enter a friend's code", submit: "Connect", body: [el("div", { className: "fields" },
    el("label", { htmlFor: "their-code" }, "Code"), code, el("label", { htmlFor: "your-name" }, "Your name"), name)],
    run: async () => {
      const answer = await call("/api/friends/accept", { code: code.value.trim(), name: name.value.trim() });
      localStorage.setItem("name", name.value.trim());
      notice(answer.text || "Connected. Choose below what they may ask you.");
    } })) reload();
};

reload();
