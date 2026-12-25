"use strict";
let settings = null;

const SHARES = [
  ["home", "Who is home", (name) => `${name} can ask how many people are in view, the names of the people I know, and when someone was last seen.`],
  ["things", "Where things are", (name) => `${name} can ask where a thing is by naming it. Things you marked as private are never told.`],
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
  const { faces, friends, rooms } = settings;
  $("faces-wait").hidden = settings.faces_ready;
  $("face-go").disabled = !settings.faces_ready;
  $("no-faces").hidden = faces.length > 0;
  keyed($("face-list"), faces, (f) => f.name, (f) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
    button("Forget", async () => {
      if (await confirmFirst(`Forget ${sentence(f.name)}'s face?`, "I'll call them someone I don't know again, also in what I remember of past visits.", "Forget it",
        () => call("/api/face/forget", { name: f.name }))) reload();
    }, { className: "danger", "aria-label": `Forget the face of ${f.name}` })), (node, f) => {
    setText(node.firstChild.firstChild, sentence(f.name));
    setText(node.firstChild.lastChild, count(f.looks, "look") + (f.looks < 3 ? ". One or two more help." : ""));
  });
  const names = rooms.map((r) => (typeof r === "string" ? r : r.name)), room = $("face-room").value;
  keyed($("face-room"), names, (r) => r, (r) => el("option", { value: r }, sentence(r)));
  if (names.includes(room)) $("face-room").value = room;
  $("face-room").hidden = $("face-room-label").hidden = names.length < 2;

  $("guard").checked = settings.guard;

  $("friends-on").checked = friends.on;
  $("friends-body").hidden = !friends.on;
  setText($("friends-text"), friends.on ? friends.text : "Off. Nobody can ask anything.");
  $("invite").disabled = $("accept").disabled = !friends.listening;
  $("no-friends").hidden = friends.friends.length > 0;
  keyed($("friend-list"), friends.friends, (f) => f.id, makeFriend, fillFriend);
  $("no-asked").hidden = friends.asked.length > 0;
  $("asked").replaceChildren(...friends.asked.map((a) => el("li", {}, el("div", {},
    el("span", {}, `${a.friend} asked ${a.what}`), el("span", { className: "hint" }, `${sentence(a.when)}. ${a.answered ? "I answered." : "I didn't answer."}`)))));

  $("about").replaceChildren(...[["Version", settings.version], ["Everything is kept in", settings.folder],
    ["Rooms", names.map(sentence).join(", ") || "None"],
    ...(settings.voice === undefined ? [] : [["This computer's microphone", settings.voice ? "Listening for \"hey Cheddar\"" : "Not in use"]])]
    .flatMap(([term, words]) => [el("dt", {}, term), el("dd", {}, words)]));
}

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
    const answer = await call("/api/face/learn", { name: $("face-name").value.trim(), agreed: true, room: $("face-room").value || undefined });
    setText($("face-result"), answer.text);
  } catch (error) {
    setText($("face-result"), error.message);
  }
  $("face-go").disabled = false;
  reload();
};

// ---- switches ----------------------------------------------------------------------------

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
  const node = el("li", { className: "friend" }, el("div", { className: "row" }, el("h3"), el("span", { className: "hint" }),
    button("Remove", async () => {
      if (await confirmFirst(`Remove ${f.name}?`, "Your Cheddars stop answering each other at once. You need a new code to connect again.", "Remove",
        () => call("/api/friends/remove", { friend: f.id }))) reload();
    }, { className: "danger", "aria-label": `Remove ${f.name}` })),
  el("p", { className: "legend" }), ...SHARES.map(([key, title]) => el("div", {}, el("label", { className: "switch" },
    el("input", { type: "checkbox", onchange: () => change("/api/friends/share", { friend: f.id, ...node.shares() }) }), el("span", {}, title)),
    el("p", { className: "hint under" }))),
  el("p", { className: "legend" }), form, result);
  const boxes = () => [...node.querySelectorAll("input[type=checkbox]")];
  node.shares = () => Object.fromEntries(SHARES.map(([key], i) => [key, boxes()[i].checked]));
  return node;
}

function fillFriend(node, f) {
  setText(node.querySelector("h3"), f.name);
  setText(node.querySelector(".hint"), `connected ${f.since}`);
  const [mine, theirs] = node.querySelectorAll(".legend");
  setText(mine, `What ${f.name} may ask you`);
  setText(theirs, `Ask ${f.name}'s Cheddar`);
  SHARES.forEach(([key, , words], i) => {
    node.querySelectorAll("input[type=checkbox]")[i].checked = f.share[key];
    setText(node.querySelectorAll(".under")[i], words(f.name));
  });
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
