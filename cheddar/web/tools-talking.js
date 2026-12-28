"use strict";
{
  // ---- the interpreter ----
  let interpreting = false, taking = null;
  const showInterpreter = (now) => {
    interpreting = now.interpreting;
    setText($("interpreter-go"), interpreting ? "Stop interpreting" : "Start interpreting");
    $("interpreter-go").disabled = !now.key;
    setText($("interpreter-now"), interpreting ? "I'm listening." : now.problem || (now.key ? "" : "This needs a Claude key. You can enter one in Settings."));
    const lines = now.lines.slice(-12).reverse();
    keyed($("interpreter-lines"), lines, (l) => l.n, () => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" }))), (node, l) => {
      const [first, second] = node.firstChild.children;
      setText(first, l.meaning || (l.meaning === null && interpreting ? "One moment" : "Not translated"));
      setText(second, l.words);
    });
  };
  $("interpreter-go").onclick = async () => {
    await attempt(() => call("/api/interpreter", { on: !interpreting }));
    again();
  };

  // ---- notes ----
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  const copy = (n) => attempt(async () => {
    const { text } = await call("/api/talking/note?id=" + n.id);
    try {
      await navigator.clipboard.writeText(text);
      return { text: "Copied." };
    } catch {        // some browsers only allow it on a page with https
      const area = el("textarea", { value: text, rows: 12, readOnly: true, "aria-label": "The notes" });
      openDialog({ title: "Copy the notes", wide: true, submit: null, cancel: "Close", body: [area] });
      area.select();
    }
  });
  const readAll = (n) => attempt(async () => {
    const { text } = await call("/api/talking/note?id=" + n.id);
    openDialog({ title: n.title, wide: true, submit: null, cancel: "Close", body: [el("p", { className: "notes" }, text)] });
  });
  const make = (n) => {
    const node = el("article", { className: "meeting" }, el("h3", {}, n.title), el("p", { className: "hint" }), el("p"), el("ul"), el("ul", { className: "todos" }), el("div", { className: "row" }));
    return node;
  };
  const update = (node, n) => {
    const now = JSON.stringify(n);
    if (node.shown === now) return;        // so that nothing loses focus
    node.shown = now;
    const [, when, gist, points, todos, row] = node.children;
    setText(when, n.sent ? `${n.when}, sent to you` : `Until ${n.when}, ${count(n.minutes, "minute")}, ${count(n.sentences, "sentence")}`);
    setText(gist, n.gist || "No summary yet. The text is kept as it was said.");
    points.replaceChildren(...n.points.map((p) => el("li", {}, p)));
    todos.replaceChildren(...n.todos.map((t, which) => el("li", {}, el("label", { className: "switch" },
      el("input", { type: "checkbox", checked: t.done, onchange: (event) => change("/api/talking/tick", { id: n.id, which, on: event.target.checked }) }), el("span", {}, `${t.who}: ${t.what}`)))));
    row.replaceChildren(...[n.sentences > 0 && button("Read all of it", () => readAll(n)), button("Copy as text", () => copy(n)),
      !n.gist && n.sentences > 0 && button("Write a summary", (event) => { event.target.disabled = true; change("/api/talking/summary", { id: n.id }).then(() => { event.target.disabled = false; }); }),
      n.friend && button(`Send to ${n.friend}`, () => change("/api/talking/send", { id: n.id })),
      button("Delete", async () => { if (await confirmFirst("Delete these notes?", `${n.title}. They can't be brought back.`, "Delete", () => call("/api/talking/remove", { id: n.id }))) again(); },
        { className: "danger", "aria-label": `Delete ${n.title}` })].filter(Boolean));
  };
  $("room-notes").onclick = async () => {
    if (taking !== null) return change("/api/talking/notes", { on: false });
    await confirmFirst("Does everybody agree?", "What is said in the room is written down until you stop it. Everybody there has to know and say yes. The sound isn't kept.", "Everybody agrees",
      () => call("/api/talking/notes", { on: true, agreed: true }));
    again();
  };
  let typing = 0;
  $("call-notes-words").oninput = () => { clearTimeout(typing); typing = setTimeout(() => again(), 300); };

  const again = part("call-notes", async () => {
    const words = $("call-notes-words").value.trim(), now = await call("/api/talking?q=" + encodeURIComponent(words));
    showInterpreter(now);
    $("interpreter").hidden = false;
    taking = now.taking;
    setText($("call-notes-how"), "Only the words are kept, never the sound. " + (now.key ? "When it's over, they go to Claude once for a short summary and a to-do list." : "With a Claude key I can also write a summary and a to-do list."));
    setText($("room-notes"), taking === null ? "Take notes in this room" : "Stop taking notes");
    setText($("room-notes-now"), taking === null ? "" : `Taking notes, ${count(taking, "sentence")} so far.`);
    $("call-notes-find").hidden = !now.any;
    $("call-notes-none").hidden = !(now.any && !now.notes.length);
    keyed($("call-notes-list"), now.notes, (n) => n.id, make, update);
  }, 2);
}
