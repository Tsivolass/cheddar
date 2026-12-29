"use strict";
{
  const send = async (path, data) => { const worked = await attempt(() => call(path, data)); refresh(); return worked; };
  const rows = (id, words) => $(id).replaceChildren(...words.map((w) => el("li", {}, w)));
  const line = (title, hint, ...rest) => el("li", {}, el("div", {}, el("strong", {}, title), el("span", { className: "hint" }, hint)), ...rest);
  const shown = {};       // what a part showed last, so that nothing is made anew under somebody's finger
  const fresh = (name, data) => { const now = JSON.stringify(data ?? null); const changed = shown[name] !== now; shown[name] = now; return changed; };
  let state;

  // Each photo goes out once, and the button says that it is being looked at.
  const photo = (go, field, path, more = () => ({})) => {
    $(go).onclick = () => $(field).click();
    $(field).onchange = async () => {
      const file = $(field).files[0];
      $(field).value = "";
      if (file) await waiting($(go), async () => send(path, { photo: await photoFrom(file, 2400), ...more() }));
    };
  };
  const waiting = async (node, work) => {
    const words = node.textContent;
    node.disabled = true;
    setText(node, "One moment");
    try { return await work(); } catch (error) { notice(error.message); return false; } finally { setText(node, words); node.disabled = false; }
  };
  const form = (id, path, data) => {
    $(id).onsubmit = async (event) => {
      event.preventDefault();
      if (await waiting(event.submitter ?? $(id).querySelector("button[type=submit]"), () => send(path, data()))) $(id).reset();
    };
  };

  const scam = () => {
    const found = state.scam;
    if (!fresh("scam", [found, state.claude])) return;
    $("scam-found").hidden = !found;
    setText($("scam-how"), found?.how || (state.claude ? "I look at it on this computer first. Then what you paste goes to Claude, which may search the web for it. No link in it is opened." : "I only look at it on this computer. With a Claude key I see more."));
    if (!found) return;
    setText($("scam-say"), found.say);
    rows("scam-signs", found.signs);
    rows("scam-do", found.do);
  };

  const letters = () => {
    const { letter, open } = state;
    if (!fresh("letters", [letter, open, state.claude])) return;
    setText($("letter-how"), (state.claude ? "The photo goes to Claude once. " : "Without a Claude key I only find the date and the amount. ") + "This explains the letter and is not legal advice. If much depends on it, ask the office or a lawyer.");
    $("letter-found").hidden = !letter;
    if (letter) {
      setText($("letter-title"), letter.title);
      setText($("letter-say"), letter.say);
      $("letter-facts").replaceChildren(...letter.facts.map((f) => line(f.what, f.words)), ...letter.details.map((words) => el("li", {}, words)));
      $("letter-keep").hidden = letter.kept;
      $("letter-day").value = letter.deadline;
    }
    $("letter-open").replaceChildren(...open.map((p) => line(p.title, [p.price, p.done ? `done, was due ${p.until}` : `until ${p.until}`].filter(Boolean).join(", "),
      button(p.done ? "Still open" : "It's done", () => send("/api/letter/done", { id: p.id, done: !p.done }), { "aria-label": `${p.title} is ${p.done ? "still open" : "done"}` }))));
  };

  const gist = () => {
    const found = state.gist;
    if (!fresh("gist", found)) return;
    $("gist-found").hidden = !found;
    setText($("gist-how"), found?.how || "");
    if (!found) return;
    setText($("gist-title"), found.title);
    setText($("gist-say"), found.say);
    $("gist-ask").hidden = !found.asks;
    $("gist-points").replaceChildren(...found.points.map((p) => el("li", {}, el("div", {}, p.words), p.link ? el("a", { href: p.link, target: "_blank", rel: "noreferrer" }, p.at) : p.at || null)));
  };

  const edit = (card) => {
    const question = el("textarea", { rows: 2, maxLength: 300, required: true, value: card.question }), answer = el("input", { maxLength: 120, required: true, value: card.answer });
    openDialog({ title: "Change this card", body: [el("label", {}, "Question", question), el("label", {}, "Answer ", answer)], run: async () => { await call("/api/card", { id: card.id, question: question.value, answer: answer.value }); refresh(); } });
  };
  const quiz = () => {
    const { decks, reminds } = state;
    $("cards-remind").checked = reminds;
    if (!fresh("quiz", decks)) return;
    keyed($("cards-decks"), decks, (d) => d.title, () => el("details", {}, el("summary"), el("ul", { className: "lines" }), el("div", { className: "row end" })), (node, deck) => {
      setText(node.querySelector("summary"), `${deck.title}: ${count(deck.cards.length, "card")}, ${deck.due ? `${deck.due} to repeat` : "nothing to repeat today"}`);
      node.querySelector("ul").replaceChildren(...deck.cards.map((c) => line(c.question, `${c.answer} (${c.due})`, button("Change", () => edit(c), { "aria-label": `Change the card: ${c.question}` }),
        button("Delete", () => send("/api/card/remove", { id: c.id }), { className: "danger", "aria-label": `Delete the card: ${c.question}` }))));
      node.querySelector(".row").replaceChildren(button("Delete all of them", async () => {
        if (await confirmFirst(`Delete the cards about ${deck.title}?`, "You can't get them back.", "Delete", () => call("/api/card/remove", { deck: deck.title }))) refresh();
      }, { className: "danger" }));
    });
  };

  const change = (field, own) => {
    const value = el("input", { maxLength: 120, autocomplete: "off", "aria-label": field.name, placeholder: field.key === "birthday" ? "3/5/1990" : "" });
    openDialog({ title: field.name, body: [value, el("p", { className: "hint" }, field.value ? `Now it is ${field.value}. Leave this empty to delete it.` : "It stays on this computer.")],
      run: async () => { await call("/api/form/detail", { name: own ? field.name : field.key, value: value.value, own }); refresh(); } });
  };
  const forms = () => {
    const { known, own, asks, last } = state.form;
    $("form-asks").checked = asks;
    if (!fresh("forms", [known, own, last])) return;
    setText($("form-how"), state.windows ? "It works in Edge, Chrome and other browsers on this computer. It stops as soon as you touch the mouse or the keyboard." : "This only works on a computer with Windows.");
    const field = (f, mine) => line(f.name, f.value || "empty", button(f.value ? "Change" : "Add", () => change(f, mine), { "aria-label": `${f.value ? "Change" : "Add"} ${f.name}` }));
    $("form-known").replaceChildren(...known.filter((f) => f.value).map((f) => field(f, false)), ...own.map((f) => field(f, true)));
    $("form-empty").replaceChildren(...known.filter((f) => !f.value).map((f) => field(f, false)));
    $("form-last").hidden = !last;
    if (!last) return;
    setText($("form-title"), `Last time I filled in ${count(last.done.length, "field")}`);
    $("form-left").replaceChildren(...last.done.map((name) => line(name, "Filled in. Check it.")), ...last.left.map((f) => line(f.name, f.why)));
  };

  // One request for all five, whichever of them is asked for.
  const load = async () => { state = await call("/api/explaining"); scam(); letters(); gist(); quiz(); forms(); for (const id of ["letters", "gist", "quiz", "forms"]) $(id).hidden = false; };
  const refresh = part("scam", load, 10);

  form("scam-form", "/api/scam", () => ({ words: $("scam-words").value }));
  form("gist-form", "/api/gist", () => ({ given: $("gist-given").value }));
  form("gist-ask", "/api/gist/ask", () => ({ question: $("gist-question").value }));
  form("cards-form", "/api/cards", () => ({ words: $("cards-words").value, about: $("cards-about").value }));
  form("form-own", "/api/form/detail", () => ({ name: $("form-name").value, value: $("form-value").value, own: true }));
  form("letter-keep", "/api/letter/keep", () => ({ deadline: $("letter-day").value }));
  photo("scam-photo-go", "scam-photo", "/api/scam", () => ({ words: $("scam-words").value }));
  photo("letter-go", "letter-photo", "/api/letter");
  photo("cards-photo-go", "cards-photo", "/api/cards", () => ({ about: $("cards-about").value }));
  $("cards-remind").onchange = () => send("/api/cards/reminder", { on: $("cards-remind").checked });
  $("form-asks").onchange = () => send("/api/form/names", { on: $("form-asks").checked });
}
