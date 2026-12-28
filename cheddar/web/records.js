"use strict";
let state = null, working = false;

const line = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), ...buttons);
function name(node, title, words = "") {
  const box = node.querySelector("div");
  setText(box.firstChild, title);
  setText(box.lastChild, words);
}
const change = async (path, data) => { await attempt(() => call(path, data)); reload(); };

async function reload() {
  try {
    state = await call("/api/records");
  } catch (error) {
    if (state) notice(error.message);
    else setText($("loading"), error.message);
    return;
  }
  if (!state.ready) { setText($("loading"), "I can't do that in this mode."); return; }
  const first = $("records").hidden;
  $("loading").hidden = true;
  $("records").hidden = false;
  const { papers, loans, notes, week, projects, exercises, plan, job } = state;
  setText($("paper-how"), state.sees ? "To read them well I send the photo to Claude, once, when you add it." : "Without a Claude key I read them by myself, which works for clear receipts.");
  keyed($("paper-list"), papers, (p) => p.id, (p) => {
    const node = line(button("Delete", async () => { if (await confirmFirst(`Delete ${p.title}?`, "The picture goes too.", "Delete", () => call("/api/paper/remove", { id: p.id }))) reload(); }, { className: "danger", "aria-label": `Delete ${p.title}` }));
    node.prepend(button("", () => viewPicture(picturePath(p.picture, "clean"), p.title), { className: "look", "aria-label": `Show ${p.title}` }));
    node.firstChild.append(el("img", { src: picturePath(p.picture, "clean"), alt: "", loading: "lazy" }));
    return node;
  }, (node, p) => name(node, p.title, sentence([p.facts, p.price].filter(Boolean).join(", "))));
  $("no-loans").hidden = loans.length > 0;
  keyed($("loan-list"), loans, (l) => l.id, (l) => line(button(l.mine ? "It's back" : "I gave it back", () => change("/api/loan/back", { id: l.id }), { "aria-label": `${l.thing} is back` })),
    (node, l) => name(node, l.thing, `${l.mine ? `${l.who} has it` : `It's ${l.who}'s`}, since ${l.when}`));
  keyed($("note-list"), notes, (n) => n.id, (n) => line(button("Done", () => change("/api/note/remove", { id: n.id }), { "aria-label": `Done: ${n.words}` })), (node, n) => name(node, n.words, [n.project, n.when].filter(Boolean).join(", ")));
  showWeek(week, projects);
  keyed($("exercise-list"), exercises, (e) => e.name, () => line(), (node, e) => name(node, e.name, `Best set ${e.best}. ${e.week} in the last 7 days. Last time ${e.last}.`));
  $("plan").replaceChildren(...plan.map((p) => el("li", {}, el("div", {}, el("strong", {}, p.file), el("span", { className: "hint" }, "to " + p.to)))));
  $("undo-row").hidden = !job;
  setText($("undo-when"), job ? `Last done ${job}` : "");
  if (first && location.hash) document.querySelector(location.hash)?.scrollIntoView();
}

// ---- your week ------------------------------------------------------------------------------------

const KINDS = [["work", "Work"], ["game", "Games"], ["video", "Videos"], ["phone", "Phone"], ["rest", "Everything else"]];
const long = (h) => { const m = Math.round(h * 60); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`; };
function showWeek(week, projects) {
  $("week-off").hidden = Boolean(week);
  $("week-on").hidden = !week;
  if (!week) return;
  const days = week.map((d) => ({ ...d, parts: KINDS.map(([k, title]) => [k, title, k === "rest" ? (d.hours.web || 0) + (d.hours.chat || 0) + (d.hours.other || 0) : d.hours[k] || 0]) }));
  days.forEach((d) => { d.total = d.parts.reduce((sum, p) => sum + p[2], 0); });
  const most = Math.max(...days.map((d) => d.total), 1);
  $("week-chart").replaceChildren(...days.flatMap((d) => [el("span", { className: "hint" }, d.day), el("div", { className: "bar" },
    ...d.parts.filter((p) => p[2] >= 1 / 60).map(([k, title, h]) => {
      const part = el("i", { className: k, tabIndex: 0, role: "img", "aria-label": `${d.day}, ${title}: ${long(h)}` });
      part.style.width = `${(h / most) * 100}%`;
      part.onpointerenter = part.onfocus = () => tip(part, `${title}: ${long(h)}`);
      part.onpointerleave = part.onblur = () => tip();
      return part;
    })), el("span", {}, d.total >= 1 / 60 ? long(d.total) : "")]));
  $("week-table").replaceChildren(el("tr", {}, el("th", {}, "Day"), ...KINDS.map(([, title]) => el("th", {}, title))),
    ...days.map((d) => el("tr", {}, el("td", {}, `${d.day} ${d.date}`), ...d.parts.map((p) => el("td", {}, p[2] >= 1 / 60 ? long(p[2]) : "-")))));
  setText($("week-projects"), projects.length ? `Projects in the last 7 days: ${projects.map((p) => `${p.name} ${p.time}`).join(", ")}.` : "");
}
let bubble = null;
function tip(part, words) {
  bubble?.remove();
  bubble = part ? el("div", { className: "tip", "aria-hidden": "true" }, words) : null;
  if (!part) return;
  document.body.append(bubble);
  const at = part.getBoundingClientRect();
  bubble.style.left = `${Math.max(6, Math.min(innerWidth - bubble.offsetWidth - 6, at.left + at.width / 2 - bubble.offsetWidth / 2))}px`;
  bubble.style.top = `${at.top - bubble.offsetHeight - 6}px`;
}

// ---- papers, notes and the last tidying -----------------------------------------------------------------

$("paper-go").onclick = () => $("paper-photo").click();
$("paper-photo").onchange = async () => {
  const file = $("paper-photo").files[0];
  $("paper-photo").value = "";
  if (!file) return;
  $("paper-go").disabled = true;
  setText($("paper-result"), "Reading it");
  try {
    setText($("paper-result"), (await call("/api/paper", { photo: await photoFrom(file, 2400), about: $("paper-about").value })).text);
    $("paper-about").value = "";
  } catch (error) {
    setText($("paper-result"), error.message);
  }
  $("paper-go").disabled = false;
  reload();
};
$("note-form").onsubmit = async (event) => {
  event.preventDefault();
  if (await attempt(() => call("/api/note/add", { words: $("note-words").value, project: $("note-project").value }))) $("note-words").value = "";
  reload();
};
$("undo").onclick = () => change("/api/undo", {});

// ---- filming a drawer ---------------------------------------------------------------------------------------

const FRAMES = 48;
$("scan-go").onclick = () => {
  if (!$("scan-place").value.trim()) { setText($("scan-result"), "First write which place it is."); $("scan-place").focus(); return; }
  $("scan-film").click();
};
const moment = (film, at) => new Promise((resolve, reject) => {
  const late = setTimeout(() => reject(new Error("I can't read that video. Try a shorter one.")), 8000);
  film.onseeked = () => { clearTimeout(late); resolve(); };
  film.currentTime = at;
});
$("scan-film").onchange = async () => {
  const file = $("scan-film").files[0];
  $("scan-film").value = "";
  if (!file || working) return;
  working = $("scan-go").disabled = true;
  $("scan-form").hidden = true;
  const address = URL.createObjectURL(file);
  try {
    const film = el("video", { muted: true, playsInline: true, preload: "auto" });
    await new Promise((resolve, reject) => { film.onloadeddata = resolve; film.onerror = () => reject(new Error("I can't read that video.")); film.src = address; });
    if (!Number.isFinite(film.duration)) {       // some recorders leave the length out until the end was seen
      await moment(film, 1e7).catch(() => {});
    }
    const length = Math.min(Number.isFinite(film.duration) ? film.duration : film.currentTime || 60, 90), n = Math.max(1, Math.min(FRAMES, Math.ceil(length * 1.5)));
    const { id } = await call("/api/scan/start", { place: $("scan-place").value });
    for (let i = 0; i < n; i++) {
      setText($("scan-result"), `Looking through it: ${Math.round((i / n) * 100)}%`);
      await moment(film, ((i + 0.5) / n) * length);
      await call("/api/scan/frame", { id, photo: toJpeg(film, film.videoWidth, film.videoHeight, 1280, 0.8) });
    }
    setText($("scan-result"), "Making the list. This can take a minute.");
    const { items } = await call("/api/scan/finish", { id });
    setText($("scan-result"), "Correct what's wrong, then press Remember this. It replaces what I knew about this place.");
    $("scan-items").replaceChildren(...items.map(scanRow));
    $("scan-form").hidden = false;
  } catch (error) {
    setText($("scan-result"), error.message);
  }
  URL.revokeObjectURL(address);
  working = $("scan-go").disabled = false;
};
function scanRow(item) {
  const row = el("div", { className: "found row" }, el("input", { type: "number", min: 1, max: 999, value: item.count, "aria-label": "How many" }), el("input", { value: item.name, maxLength: 60, required: true, "aria-label": "What" }),
    el("input", { className: "where", value: item.where, maxLength: 40, placeholder: "where in it", "aria-label": "Where in it" }), button("×", () => row.remove(), { className: "more", "aria-label": `Leave out ${item.name}` }));
  return row;
}
$("scan-form").onsubmit = async (event) => {
  event.preventDefault();
  const items = [...$("scan-items").children].map((row) => { const [n, what, where] = row.querySelectorAll("input"); return { count: Number(n.value) || 1, name: what.value, where: where.value }; });
  try {
    setText($("scan-result"), (await call("/api/scan/keep", { place: $("scan-place").value, items })).text);
    $("scan-form").hidden = true;
  } catch (error) {
    setText($("scan-result"), error.message);
  }
};
$("scan-drop").onclick = () => { $("scan-form").hidden = true; setText($("scan-result"), "Thrown away."); };

reload();
setInterval(() => { if (!document.hidden && !working) reload(); }, 15000);
