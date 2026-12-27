"use strict";
let state = null;

const COLOURS = ["warm white", "white", "daylight", "red", "orange", "yellow", "green", "turquoise", "blue", "purple", "pink"];
const RISKY = { off: "Turn off", restart: "Restart", sleep: "Put to sleep" };
const LIGHTS = { hue: "Philips Hue", wiz: "WiZ", assistant: "Home Assistant" };

async function reload() {
  try {
    state = await call("/api/control");
  } catch (error) {
    if (state) notice(error.message);
    else setText($("loading"), error.message);
    return;
  }
  const first = $("control").hidden;
  $("loading").hidden = true;
  $("control").hidden = false;
  show();
  if (first && location.hash) document.querySelector(location.hash)?.scrollIntoView();
}
const change = async (path, data) => {
  const worked = await attempt(() => call(path, data));
  await reload();
  return worked;
};
const act = (action, sure = false) => attempt(() => call("/api/do", { action, sure }));

/** Something with buttons on the right. */
const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), ...buttons);
function name(node, title, words = "") {
  setText(node.firstChild.firstChild, title);
  setText(node.firstChild.lastChild, words);
}

function show() {
  const { computers, tv, rules, quiet } = state;
  const places = [...computers.map((c) => [c.here ? "here" : c.id, c.name]), ...(tv ? [["tv", "tv"]] : [])], chosen = $("where").value;
  keyed($("where"), places, ([id]) => id, ([id]) => el("option", { value: id }), (node, [, title]) => setText(node, sentence(title)));
  $("where").value = places.some(([id]) => id === chosen) ? chosen : places.some(([id]) => id === localStorage.getItem("where")) ? localStorage.getItem("where") : "here";

  $("counting").hidden = !state.off;
  $("counting").replaceChildren(...(state.off ? [`${sentence(state.off)} is about to turn off. `, button("Stop that", () => act({ do: "power", way: "cancel" }).then(reload), { className: "small" })] : []));
  keyed($("computers"), [...computers, ...(tv ? [{ id: "tv", name: "tv", wakes: tv.wakes }] : [])], (c) => c.id, makePlace, (node, c) => {
    name(node, sentence(c.name === "tv" ? "TV" : c.name), c.here ? "This is where I run" : c.wakes ? "" : c.id === "tv" ? "I can only turn it off: it didn't tell me how to turn it on" : "I can't turn it on yet: it hasn't told me how");
  });

  $("no-rules").hidden = rules.length > 0;
  keyed($("rule-list"), rules, (r) => r.id, makeRule, (node, r) => {
    name(node, r.when, `${sentence(r.does)}${r.name ? `. ${sentence(r.name)}` : ""}`);
    node.querySelector("input").checked = r.on;
  });
  const typing = document.activeElement;
  if (typing !== $("empty")) $("empty").value = state.empty_for;
  $("quiet-on").checked = Boolean(quiet);
  $("quiet-from").disabled = $("quiet-to").disabled = !quiet;
  if (quiet && ![$("quiet-from"), $("quiet-to")].includes(typing)) [$("quiet-from").value, $("quiet-to").value] = quiet;
  if (typing !== $("city")) $("city").value = state.city || "";

  $("lights-none").hidden = state.lights.length > 0;
  showConnections();
}

// ---- telling it what to do -------------------------------------------------------------------

$("tell").onsubmit = async (event) => {
  event.preventDefault();
  const words = $("tell-words").value.trim();
  setText($("tell-answer"), "One moment");
  try {
    setText($("tell-answer"), (await call("/api/say", { text: words })).text);
    $("tell-words").value = "";
  } catch (error) {
    setText($("tell-answer"), error.message);
  }
  reload();
};

// ---- calls, the kitchen, the calendar and habits ------------------------------------------------------

async function everyday() {
  let now;
  try {
    now = await call("/api/everyday");
  } catch {
    return;  // the next try may work
  }
  $("people").hidden = !now.friends.length;
  const ring = (f, video) => async () => { if (await attempt(() => call("/api/call/start", { friend: f.id, video }))) location.href = "/#call"; };
  keyed($("callable"), now.friends, (f) => f.id, (f) => line(button("Call", ring(f, false), { "aria-label": `Call ${f.name}` }), button("Video call", ring(f, true), { "aria-label": `Video call ${f.name}` })),
    (node, f) => name(node, f.name));
  $("no-shopping").hidden = now.shopping.length > 0;
  keyed($("shopping"), now.shopping, (n) => n, (n) => line(button("Got it", () => call("/api/shopping/remove", { name: n }).then(everyday, (error) => notice(error.message)), { "aria-label": `Got the ${n}` })),
    (node, n) => name(node, sentence(n)));
  setText($("fridge-now"), now.fridge ? `In the fridge ${now.fridge.when}: ${now.fridge.items.map((i) => i.name + (i.low ? " (nearly empty)" : "")).join(", ")}.` : "");
  if (!now.sees) setText($("fridge-result"), "That needs Claude: Settings, Claude.");
  $("fridge-go").disabled = !now.sees || looking;
  $("coming-panel").hidden = !now.coming.length;
  keyed($("coming"), now.coming, (e) => `${e.when} ${e.title}`, (e) => line(e.own && button("Delete", () => call("/api/calendar/remove", { id: e.own }).then(everyday), { className: "danger", "aria-label": `Delete ${e.title}` })),
    (node, e) => name(node, sentence(e.title), sentence(e.when) + (e.place ? `, ${e.place}` : "")));
  const answer = (h, yes) => async () => { await attempt(() => call("/api/habit", { n: h.n, words: h.words, yes })); reload(); everyday(); };
  keyed($("habits"), now.habits, (h) => `${h.n} ${h.words}`, (h) => line(button("Yes, do that", answer(h, true)), button("No", answer(h, false))), (node, h) => name(node, h.words, "I noticed that you do this often"));
}
$("shopping-form").onsubmit = async (event) => {
  event.preventDefault();
  if (await attempt(() => call("/api/shopping/add", { name: $("shopping-name").value.trim() }))) $("shopping-name").value = "";
  everyday();
};

let looking = false;
$("fridge-go").onclick = () => $("fridge-photo").click();
$("fridge-photo").onchange = async () => {
  const file = $("fridge-photo").files[0];
  $("fridge-photo").value = "";
  if (!file) return;
  looking = $("fridge-go").disabled = true;
  setText($("fridge-result"), "Looking");
  const address = URL.createObjectURL(file);
  try {
    const picture = el("img", { src: address });
    try { await picture.decode(); } catch { throw new Error("I can't read that picture."); }
    const scale = Math.min(1, 1800 / Math.max(picture.naturalWidth, picture.naturalHeight));
    const sheet = el("canvas", { width: Math.round(picture.naturalWidth * scale), height: Math.round(picture.naturalHeight * scale) });
    sheet.getContext("2d").drawImage(picture, 0, 0, sheet.width, sheet.height);
    const { text, ask } = await call("/api/fridge", { photo: sheet.toDataURL("image/jpeg", 0.85).split(",")[1] });
    const reply = (words) => async () => { setText($("fridge-result"), (await call("/api/say", { text: words })).text); everyday(); };
    $("fridge-result").replaceChildren(text + " ", ...(ask ? [button("Yes", reply("yes"), { className: "small" }), " ", button("No", reply("no"), { className: "small" })] : []));
  } catch (error) {
    setText($("fridge-result"), error.message);
  }
  URL.revokeObjectURL(address);
  looking = false;
  everyday();
};

// ---- the remote ---------------------------------------------------------------------------------

$("where").onchange = () => localStorage.setItem("where", $("where").value);
const there = () => ($("where").value === "here" ? {} : { on: $("where").value });
$("player").onclick = async (event) => {
  const { way, volume } = event.target.dataset;
  if (way) await act({ do: "media", way, ...there() });
  if (volume) await act({ do: "volume", way: volume, ...there() });
  if (way) setTimeout(playing, 1000);
};

async function playing() {
  if (document.hidden || !state?.spotify.on) return;
  try {
    const { now } = await call("/api/playing");
    $("now").hidden = !now;
    if (now) setText($("now"), `Spotify${now.device ? ` on ${now.device}` : ""}: ${now.title}${now.by ? `, by ${now.by}` : ""}${now.playing ? "" : " (paused)"}`);
  } catch { /* the next try may work */ }
}

function lampControls(what) {
  const light = (rest) => act({ do: "light", ...(what ? { what } : {}), ...rest });
  const colour = el("select", { "aria-label": `Colour of ${what || "all lights"}`, onchange: () => {
    if (colour.value) light({ way: "set", colour: colour.value });
    colour.value = "";
  } }, el("option", { value: "" }, "Colour"), COLOURS.map((c) => el("option", { value: c }, sentence(c))));
  return [["On", "on"], ["Off", "off"], ["Dimmer", "dimmer"], ["Brighter", "brighter"]].map(([title, way]) =>
    button(title, () => light({ way }), { "aria-label": `${title}: ${what || "all lights"}` })).concat(colour);
}
async function showLamps() {
  let found;
  try {
    found = await call("/api/lights");
  } catch (error) {
    return setText($("lights-trouble"), error.message);
  }
  setText($("lights-trouble"), found.trouble);
  const rooms = [...new Set(found.lamps.map((l) => l.room).filter(Boolean))];
  const rows = [...(found.lamps.length ? [{ id: "all", name: "All lights", what: "" }] : []), ...rooms.map((r) => ({ id: "room " + r, name: r, what: r })),
    ...found.lamps.map((l) => ({ ...l, what: l.name }))];
  keyed($("lamps"), rows, (r) => `${r.id} ${r.name}`, (r) => {
    const node = line(el("div", { className: "row tight" }, ...lampControls(r.what), r.system && r.system !== "assistant" && button("Rename", () => renameLamp(r))));
    node.classList.add("lamp");
    return node;
  }, (node, r) => name(node, sentence(r.name), r.system ? r.room : ""));
}
async function renameLamp(lamp) {
  const input = el("input", { id: "lamp-name", maxLength: 30, required: true, autocomplete: "off", value: lamp.name });
  if (await openDialog({ title: `Rename ${lamp.name}`, body: [el("div", { className: "fields" }, el("label", { htmlFor: "lamp-name" }, "Name"), input)],
    run: () => call("/api/lights/rename", { id: lamp.id, name: input.value.trim() }) })) showLamps();
}

// ---- computers and the TV -------------------------------------------------------------------------

function makePlace(place) {
  const on = place.here ? {} : { on: place.id };
  const power = (way) => async () => {
    if (RISKY[way] && place.id !== "tv") {
      const title = way === "sleep" ? `Put ${the(place.name)} to sleep?` : `${RISKY[way]} ${the(place.name)}?`;
      if (!await confirmFirst(title, "Programs with work that isn't saved may stop it, or lose that work.", RISKY[way], () => call("/api/do", { action: { do: "power", way, ...on }, sure: true }).then((a) => notice(a.text)))) return;
    } else await act({ do: "power", way, ...on });
    reload();
  };
  const ways = place.id === "tv" ? [["Turn on", "on"], ["Turn off", "off"]]
    : [...(place.here ? [] : [["Turn on", "on"]]), ["Lock", "lock"], ["Screen off", "screen off"], ["Sleep", "sleep"], ["Restart", "restart"], ["Turn off", "off"]];
  const node = line(el("div", { className: "row tight" }, ways.map(([title, way]) => button(title, power(way), { "aria-label": `${title}: ${place.name}` }))));
  node.classList.add("lamp");
  return node;
}

// ---- rules -----------------------------------------------------------------------------------------

function makeRule(r) {
  const node = line(
    el("label", { className: "switch" }, el("input", { type: "checkbox", onchange: (event) => change("/api/rule/switch", { id: r.id, on: event.target.checked }) }), el("span", {}, "On")),
    r.sort === "rule" && button("Try it", async () => {
      try {
        await call("/api/rule/run", { id: r.id });
      } catch (error) {
        if (!/needs a yes/.test(error.message)) return notice(error.message);
        await confirmFirst("Try this rule now?", `${sentence(node.item.does)}.`, "Try it", () => call("/api/rule/run", { id: r.id, sure: true }));
      }
    }),
    button("Delete", async () => {
      if (await confirmFirst("Delete this?", `${node.item.when}: ${node.item.does}.`, "Delete", () => call("/api/rule/remove", { id: r.id }))) reload();
    }, { className: "danger", "aria-label": `Delete: ${r.when}` }));
  return node;
}
$("rule-form").onsubmit = async (event) => {
  event.preventDefault();
  if (await change("/api/rule/add", { text: $("rule-words").value.trim() })) $("rule-words").value = "";
};
$("empty").onchange = () => change("/api/empty", { minutes: Math.round(Number($("empty").value)) });
$("quiet-on").onchange = () => change("/api/quiet", { on: $("quiet-on").checked });
$("quiet-from").onchange = $("quiet-to").onchange = () => {
  if ($("quiet-from").value && $("quiet-to").value) change("/api/quiet", { on: true, from: $("quiet-from").value, to: $("quiet-to").value });
};
$("city-form").onsubmit = (event) => { event.preventDefault(); change("/api/city", { name: $("city").value.trim() }); };

// ---- connections ----------------------------------------------------------------------------------------

const steps = (...items) => el("ol", {}, items.map((item) => el("li", {}, item)));
const field = (id, title, props = {}) => [el("label", { htmlFor: id }, title), el("input", { id, autocomplete: "off", ...props })];

const CONNECT = {
  async name() {
    const [label, input] = field("computer-name", "Name", { maxLength: 30, required: true, value: state.computers[0].name });
    if (await openDialog({ title: "What do you call this computer?", body: [el("p", {}, `For example "main pc". Then you can say "turn off the main pc".`), el("div", { className: "fields" }, label, input)],
      run: () => call("/api/computer/name", { name: input.value.trim() }) })) reload();
  },
  async tv() {
    const [label, input] = field("tv-address", "Address", { maxLength: 40, placeholder: "I'll look for it" });
    const now = el("p", { className: "hint", role: "status" });
    let watch = 0;
    const done = await openDialog({ title: "Add your LG TV", submit: "Add", body: [
      steps("Turn the TV on. It has to be in the same network as this computer.", "Press Add, then choose Accept on the TV with its remote."),
      el("div", { className: "fields" }, label, input), el("p", { className: "hint" }, "Leave the address empty first. If I can't find the TV, it is on the TV under Settings, Network."), now],
      run: async () => {
        watch = setInterval(async () => { try { setText(now, (await call("/api/control")).pairing); } catch { /* it goes on */ } }, 1000);
        try {
          notice((await call("/api/tv/pair", { address: input.value.trim() })).text);
        } finally {
          clearInterval(watch);
          setText(now, "");
        }
      } });
    clearInterval(watch);
    if (done) reload();
  },
  async spotify() {
    if (!["127.0.0.1", "localhost", "[::1]"].includes(location.hostname))
      return openDialog({ title: "Connect Spotify", submit: null, cancel: "Close", body: [el("p", {}, "Do this once, on the computer where Cheddar runs. After that it works from here too.")] });
    const [label, input] = field("spotify-client", "Client ID", { maxLength: 80, required: true, value: state.spotify.client });
    const back = el("input", { id: "spotify-back", readOnly: true, value: state.spotify.back, onfocus: () => back.select() });
    await openDialog({ title: "Connect Spotify", submit: "Connect", body: [
      steps(["Open ", el("a", { href: "https://developer.spotify.com/dashboard", target: "_blank", rel: "noreferrer" }, "developer.spotify.com/dashboard"), ", sign in with your Premium account and press Create app."],
        "Give it any name. As Redirect URI, copy this address exactly:", "Tick Web API, save, and copy the Client ID into the box here. I don't need the secret."),
      el("div", { className: "fields" }, el("label", { htmlFor: "spotify-back" }, "Redirect URI"), back, label, input)],
      run: async () => { location.href = (await call("/api/spotify/begin", { client: input.value.trim() })).url; } });
  },
  async lights() {
    const sort = el("select", { id: "lights-sort" }, Object.entries(LIGHTS).map(([value, title]) => el("option", { value }, title)));
    const how = el("p"), extra = el("div", { className: "fields" });
    const fill = () => {
      setText(how, { hue: "Press the round button on the Hue bridge, then press Add within half a minute.",
        wiz: "The lamps have to be on. In the WiZ app, Allow local communication has to be on: Settings, Security.",
        assistant: "For lamps of any other brand that Home Assistant knows. Make the token there: press your name, Security, Create token." }[sort.value]);
      extra.replaceChildren(...{ hue: field("lights-address", "Address", { maxLength: 60, placeholder: "I'll look for it" }),
        wiz: field("lights-key", "Key", { maxLength: 64, placeholder: "only the newest lamps need one" }),
        assistant: [...field("lights-address", "Address", { maxLength: 200, required: true, placeholder: "http://homeassistant.local:8123" }), ...field("lights-key", "Token", { maxLength: 500, required: true, type: "password" })] }[sort.value]);
    };
    sort.onchange = fill;
    fill();
    const value = (id) => extra.querySelector("#" + id)?.value.trim() || "";
    if (await openDialog({ title: "Add lights", submit: "Add", body: [el("div", { className: "fields" }, el("label", { htmlFor: "lights-sort" }, "Brand"), sort), how, extra],
      run: async () => notice((await call("/api/lights/add", { system: sort.value, address: value("lights-address"), key: value("lights-key") })).text) })) {
      reload();
      showLamps();
    }
  },
};
const remove = (what, words, path, data = {}) => button("Remove", async () => {
  if (await confirmFirst(`Remove ${what}?`, words, "Remove", () => call(path, data))) { reload(); showLamps(); }
}, { className: "danger", "aria-label": `Remove ${what}` });

function showConnections() {
  const { computers, tv, spotify, lights } = state;
  const rows = [
    { id: "name", title: "This computer", words: `I call it ${the(computers[0].name)}`, nodes: () => [button("Rename", CONNECT.name)] },
    tv ? { id: "tv", title: "LG TV", words: `At ${tv.address}. YouTube opens in way ${tv.way} of 4`, nodes: () => [
      button("Videos don't open", () => change("/api/tv/youtube", {})), remove("the TV", "You can add it again whenever you like.", "/api/tv/remove")] }
      : { id: "no tv", title: "LG TV", words: "Not added", nodes: () => [button("Add", CONNECT.tv)] },
    spotify.on ? { id: "spotify", title: "Spotify", words: "Connected", nodes: () => [remove("Spotify", "I forget the sign-in. Your account and playlists stay as they are.", "/api/spotify/off")] }
      : { id: "no spotify", title: "Spotify", words: "Not connected. It needs Premium", nodes: () => [button("Connect", CONNECT.spotify)] },
    ...lights.map((system) => ({ id: system, title: LIGHTS[system], words: "Added", nodes: () => [
      ...(system === "wiz" ? [button("Look again", () => change("/api/lights/add", { system }).then(showLamps))] : []),
      remove(LIGHTS[system], "The lamps stay as they are, I just can't reach them any more.", "/api/lights/remove", { system })] })),
    { id: "lights", title: "Lights", words: "Philips Hue, WiZ, or anything in Home Assistant", nodes: () => [button("Add", CONNECT.lights, { "aria-label": "Add lights" })] },
  ];
  keyed($("connection-list"), rows, (r) => r.id, (r) => line(...r.nodes()), (node, r) => name(node, r.title, r.words));
}

reload().then(() => { showLamps(); playing(); everyday(); });
setInterval(() => { if (!document.hidden && !busy()) reload(); }, 5000);
setInterval(playing, 15000);
setInterval(() => { if (!document.hidden && !busy()) everyday(); }, 10000);
