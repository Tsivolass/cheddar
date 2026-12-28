"use strict";
{
  let steps = null;     // the open list of steps: {id, list, show}

  const again = part("showing", async () => {
    const state = await call("/api/showing"), busy = state.watching || Boolean(state.doing);
    $("showing-not").hidden = state.windows;
    $("showing-start").hidden = !state.windows || busy;
    $("showing-now").hidden = !state.watching;
    $("showing-doing").hidden = !state.doing;
    setText($("showing-doing").firstChild, state.doing ? `I'm doing this: ${state.doing}` : "");
    keyed($("showing-list"), state.rows, (r) => r.id, line, (node, r) => {
      setText(node.querySelector("strong"), sentence(r.name));
      setText(node.querySelector(".hint"), `${count(r.steps.length, "step")}, shown ${r.when}${r.runs ? `, done ${count(r.runs, "time")}` : ""}`);
      node.querySelector("button").disabled = busy || !state.windows;
      node.lastChild.setAttribute("aria-label", `Choices for ${r.name}`);
    });
    if (steps) steps.show(state.rows.find((r) => r.id === steps.id));

    const pointing = state.pointing;
    $("pointing").hidden = false;
    $("pointing-on").checked = pointing.on;
    $("pointing-on").disabled = !pointing.ready;
    setText($("pointing-how"), !state.windows ? "This works on Windows." : !pointing.ready ? "I need a Claude key for that, and to be allowed to send pictures." :
      `I leave out private windows, banks and password managers. Today I sent ${count(pointing.today, "picture")}, and I stop at ${pointing.most}. Say "next" for the next step, "click it for me", or "thanks" when you're done.`);
  }, 4);
  const change = (path, data) => async () => { await attempt(() => call(path, data)); again(); };

  function line() {
    const more = button("\u22ef", () => openMenu(sentence(node.item.name), [
      { text: "Steps", run: () => openSteps(node.item) }, { text: "Rename", run: () => rename(node.item.id, node.item.name) }, { text: "Delete", danger: true, run: () => remove(node.item) }], more), { className: "more" });
    const node = el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), button("Do it", () => run(node.item)), more);
    return node;
  }

  async function remove(row) {
    if (await confirmFirst(`Delete ${row.name}?`, "You would have to show me again.", "Delete", () => call("/api/showing/remove", { id: row.id }))) again();
  }

  async function rename(id, name) {
    const input = el("input", { value: name, maxLength: 60, required: true, "aria-label": "Name" });
    await openDialog({ title: "What shall I call it?", body: [el("p", { className: "hint" }, "That's also what you say when you want me to do it."), input], run: () => call("/api/showing/name", { id, name: input.value }) });
    again();
  }

  async function run(row) {
    const inputs = row.asks.map((n) => [n, el("textarea", { rows: 2, maxLength: 2000, required: true, "aria-label": `Text for step ${row.steps.findIndex((s) => s.n === n) + 1}` })]);
    const start = () => call("/api/showing/run", { id: row.id, sure: true, answers: Object.fromEntries(inputs.map(([n, input]) => [n, input.value])) });
    if (!inputs.length && !row.risks.length) await attempt(start);
    else await openDialog({ title: sentence(row.name), submit: "Do it", run: start, body: [
      ...inputs.map(([, input]) => el("label", {}, inputs.length > 1 ? input.getAttribute("aria-label") : "What shall I type?", input)),
      row.risks.length ? el("p", {}, `This ${row.risks.join(" and ")}.`) : null].filter(Boolean) });
    again();
  }

  async function openSteps(row) {
    const list = el("ul", { className: "lines" });
    steps = { id: row.id, list, show: (now) => { if (now) keyed(list, now.steps, (s) => s.n, (s) => step(row.id, s), (node, s) => { setText(node.querySelector("strong"), s.say); }); } };
    steps.show(row);
    await openDialog({ title: sentence(row.name), body: [list], submit: null, cancel: "Close" });
    steps = null;
  }

  function step(id, s) {
    const node = el("li", {}, el("div", {}, el("strong")));
    if (s.picture) node.prepend(button("", () => viewPicture(picturePath(s.picture, "clean"), s.say), { className: "look", "aria-label": `Show where: ${s.say}` }));
    if (s.picture) node.firstChild.append(el("img", { src: picturePath(s.picture, "clean"), alt: "", loading: "lazy" }));
    if (s.write) node.append(button("Show text", () => editText(id, node.item)));
    node.append(button("Delete", change("/api/showing/step", { id, step: s.n, delete: true }), { className: "danger", "aria-label": `Delete this step: ${s.say}` }));
    return node;
  }

  async function editText(id, s) {
    let words;
    if (!await attempt(async () => { words = (await call("/api/showing/text", { id, step: s.n })).words; })) return;
    const input = el("textarea", { rows: 3, maxLength: 2000, value: words, "aria-label": "What I type" }), ask = el("input", { type: "checkbox", checked: s.ask });
    const free = () => { input.disabled = ask.checked; };
    ask.onchange = free;
    free();
    await openDialog({ title: "What I type here", body: [input, el("label", { className: "switch" }, ask, " Ask me each time")],
      run: () => call("/api/showing/step", ask.checked ? { id, step: s.n, ask: true } : { id, step: s.n, ask: false, text: input.value }) });
    again();
  }

  $("showing-start").onsubmit = async (event) => {
    event.preventDefault();
    if (await attempt(() => call("/api/showing/watch", { name: $("showing-name").value }))) $("showing-name").value = "";
    again();
  };
  $("showing-done").onclick = async () => {
    let unnamed;
    await attempt(async () => { const answer = await call("/api/showing/finish", {}); unnamed = answer.unnamed; return answer; });
    if (unnamed) await rename(unnamed, "");
    again();
  };
  $("showing-cancel").onclick = change("/api/showing/cancel", {});
  $("showing-stop").onclick = change("/api/showing/stop", {});
  $("pointing-on").onchange = () => change("/api/pointing", { on: $("pointing-on").checked })();
}
