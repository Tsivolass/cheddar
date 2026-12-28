"use strict";
// The parts of Settings about this computer: typing into other programs, dictation, and what is kept track of.
let here = null;

async function reloadComputer() {
  try {
    here = await call("/api/computer");
  } catch {
    return;     // settings.js says what is wrong
  }
  const first = $("typing").hidden;
  $("typing").hidden = $("keeping").hidden = !here.ready;
  if (!here.ready) return;
  $("typing-cannot").hidden = here.types;
  keyed($("app-list"), here.apps, (a) => a.key, (a) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), button("Change", () => editApp(node(a).item), { "aria-label": `Change ${a.name}` })), (row, a) => {
    setText(row.firstChild.firstChild, a.name);
    setText(row.firstChild.lastChild, `${a.ask ? "To ask something" : "For messages"}. ${a.jump ? `Jumps with ${a.jump}` : a.ask ? "No keys needed" : a.key === "instagram" ? "Opens the chat by its address, so tell me their Instagram name below" : "No keys yet"}${a.own ? ". Changed by you" : ""}`);
  });
  keyed($("alias-list"), here.names, (n) => `${n.app} ${n.who}`, (n) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
    button("Remove", () => computerChange("/api/typing/name", { who: n.who, app: n.app, name: "" }), { className: "danger", "aria-label": `Remove the name for ${n.who}` })), (row, n) => {
    setText(row.firstChild.firstChild, `${n.who} is "${n.name}"`);
    setText(row.firstChild.lastChild, `On ${here.apps.find((a) => a.key === n.app)?.name || n.app}`);
  });
  keyed($("dictation"), ["off", ...here.hold], (k) => k, (k) => el("option", { value: k }, k === "off" ? "Off" : sentence(k)));
  $("dictation").value = here.dictation;
  $("dictation").disabled = !here.types;
  $("rewind-row").hidden = $("posture-row").hidden = !here.camera;
  for (const id of ["rewind", "posture"]) $(`${id}-row`).nextElementSibling.hidden = !here.camera;
  for (const id of ["rewind", "screen", "week", "posture", "done", "unity"]) $(`keep-${id}`).checked = here[id];
  $("skip-form").hidden = !here.screen;
  $("screen-forget").hidden = !here.seen;
  keyed($("skipped"), here.skipped, (s) => s, (s) => button(`${sentence(s)} ×`, () => computerChange("/api/screen/skip", { name: s, on: false }), { className: "small", "aria-label": `Don't skip ${s} any more` }));
  if (first && ["#typing", "#keeping"].includes(location.hash)) document.querySelector(location.hash).scrollIntoView();
}
const node = (a) => [...$("app-list").children].find((row) => row.dataset.key === a.key);
const computerChange = async (path, data) => { await attempt(() => call(path, data)); reloadComputer(); };

/** Change the keys of a program, or add one. */
async function editApp(a = null) {
  const name = el("input", { id: "app-name", value: a?.name || "", maxLength: 30, required: true, autocomplete: "off", placeholder: "Guilded", readOnly: Boolean(a) });
  const jump = el("input", { id: "app-jump", value: a?.jump || "", maxLength: 40, autocomplete: "off", placeholder: "Ctrl+K" });
  // Pressing the keys writes them down. Tab and typing the words still work.
  jump.onkeydown = (event) => {
    const held = [event.ctrlKey && "Ctrl", event.altKey && "Alt", event.shiftKey && "Shift"].filter(Boolean), key = event.key;
    if (["Control", "Alt", "Shift", "Meta", "Tab"].includes(key)) return;
    const letter = /^(?:Key|Digit)(.)$/.exec(event.code)?.[1];
    if (/^F\d+$/.test(key) || (event.ctrlKey || event.altKey) && (letter || key === "/")) {
      event.preventDefault();
      jump.value = [...held, letter || key].join("+");
    }
  };
  const site = el("input", { id: "app-site", value: a?.site || "", maxLength: 300, autocomplete: "off", placeholder: "only if it runs in the browser" });
  const box = (text, checked) => el("label", { className: "switch" }, el("input", { type: "checkbox", checked }), el("span", {}, text));
  const ask = box("It's something to ask, like Claude, not a chat with people", a?.ask || false);
  const down = box("The first result has to be chosen with the arrow down key", a?.down || false);
  const sends = box("It sends with Ctrl+Enter instead of Enter", a?.sends || false);
  const ticked = (row) => row.firstChild.checked;
  const reset = a?.own && button(PRESET(a) ? "Back to how it was" : "Remove", async () => { document.querySelector("dialog").close(); await computerChange("/api/typing/reset", { key: a.key }); }, { className: "danger" });
  const saved = await openDialog({ title: a ? a.name : "Add a program", body: [
    el("div", { className: "fields" }, el("label", { htmlFor: "app-name" }, "Name"), name, el("label", { htmlFor: "app-jump" }, "Keys to jump to somebody"), jump, el("label", { htmlFor: "app-site" }, "Web address"), site),
    el("p", { className: "hint" }, "Click into the field and press the keys, or write them. They open the search where you type a name."), ask, down, sends, reset && el("div", { className: "row" }, reset)],
  run: async () => notice((await call("/api/typing/app", { name: name.value, jump: jump.value, site: site.value, ask: ticked(ask), down: ticked(down), sends: ticked(sends) })).text) });
  if (saved) reloadComputer();
}
const PRESET = (a) => a.known;
$("app-add").onclick = () => editApp();
$("alias-add").onclick = async () => {
  const who = el("input", { id: "alias-who", maxLength: 60, required: true, autocomplete: "off", placeholder: "Fame" }), name = el("input", { id: "alias-name", maxLength: 60, required: true, autocomplete: "off" });
  const app = el("select", { id: "alias-app" }, ...here.apps.filter((a) => !a.ask).map((a) => el("option", { value: a.key }, a.name)));
  if (await openDialog({ title: "Add a name", body: [el("div", { className: "fields" }, el("label", { htmlFor: "alias-who" }, "I call them"), who, el("label", { htmlFor: "alias-app" }, "In"), app, el("label", { htmlFor: "alias-name" }, "They're called"), name)],
    run: () => call("/api/typing/name", { who: who.value, app: app.value, name: name.value }) })) reloadComputer();
};
$("dictation").onchange = () => computerChange("/api/computer", { dictation: $("dictation").value });
for (const id of ["rewind", "screen", "posture", "done", "unity"]) $(`keep-${id}`).onchange = () => computerChange("/api/computer", { [id]: $(`keep-${id}`).checked });
$("keep-week").onchange = async () => {
  if ($("keep-week").checked) return computerChange("/api/computer", { week: true });
  await confirmFirst("Switch it off?", "What I have about your time is deleted.", "Switch off", () => call("/api/computer", { week: false }));
  reloadComputer();
};
$("skip-form").onsubmit = (event) => {
  event.preventDefault();
  computerChange("/api/screen/skip", { name: $("skip-name").value, on: true });
  $("skip-name").value = "";
};
$("screen-forget").onclick = () => computerChange("/api/screen/forget", {});
reloadComputer();
