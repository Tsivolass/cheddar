"use strict";
{
  let now = null, running = false;
  const options = (select, names, words = (n) => n, chosen = "") => {
    const list = JSON.stringify(names);
    if (select.shown === list) return;
    select.shown = list;
    const before = select.value || chosen;
    select.replaceChildren(...names.map((n) => el("option", { value: n }, words(n))));
    if (names.includes(before)) select.value = before;
  };
  /** Only draws something again when it is different, so that nothing loses focus. */
  const changed = (node, item) => {
    const list = JSON.stringify(item);
    if (node.shown === list) return false;
    node.shown = list;
    return true;
  };
  const post = async (path, data) => {
    await attempt(() => call(path, data));
    await again();
  };
  const ICONS = { "+": "added", "-": "removed" };

  // ---- what did I break ----
  const file = (f) => {
    const about = [f.deleted ? "Deleted" : f.new ? "New" : "Changed", f.at, f.names.length ? `has ${f.names.join(", ")}` : ""].filter(Boolean).join(", ");
    const lines = f.lines.map((x) => el("div", { className: ICONS[x.kind] }, `${x.kind} ${x.n}  ${x.text}`));
    return el("li", {}, el("div", {}, el("strong", {}, f.path), el("span", { className: "hint" }, about),
      lines.length ? el("details", { open: f.score > 0 }, el("summary", {}, "The changed lines"), el("pre", { className: "diff" }, ...lines)) : null));
  };
  const showBroke = (b) => {
    setText($("broke-answer"), b ? b.answer : "");
    setText($("broke-how"), b ? `${b.project}, since ${b.since}.${b.git ? "" : " Without git I only know which files changed, not which lines."}` : "");
    $("broke-explain").hidden = !b || !b.files.length || !now.claude;
    if (!changed($("broke-files"), b)) return;
    setText($("broke-explained"), "");
    const slow = b ? b.slow.map((s) => el("li", {}, el("div", {}, el("strong", {}, s.line ? `${s.path}, line ${s.line}` : s.path), el("span", { className: "hint" }, s.line ? `${sentence(s.what)} in ${s.method}` : sentence(s.what))))) : [];
    const errors = b ? b.errors.map((e) => el("li", {}, el("div", {}, el("strong", { className: "problem" }, e.file ? `${e.file}, line ${e.line}` : "Error"), el("span", { className: "hint" }, e.words)))) : [];
    $("broke-files").replaceChildren(...errors, ...slow, ...(b ? b.files.map(file) : []));
  };

  // ---- missing pieces ----
  const showScene = (s) => {
    setText($("missing-answer"), s ? `${s.answer}${s.unread ? ` ${count(s.unread, "file")} saved as binary couldn't be read.` : ""}` : "");
    if (!changed($("missing-list"), s)) return;
    $("missing-list").replaceChildren(...(s ? s.rows.map((r) => el("li", {}, el("div", {}, el("strong", {}, r.where || r.file), el("span", { className: "hint" }, `${sentence(r.what)}. ${r.file}`)))) : []));
    if (s && s.total > s.rows.length) $("missing-list").append(el("li", {}, el("div", {}, `And ${s.total - s.rows.length} more.`)));
  };

  // ---- translating ----
  let from = 0;
  const chosen = () => [...$("texts-languages").querySelectorAll("input:checked")].map((box) => box.value);
  const textRow = (row) => {
    const box = el("textarea", { rows: 2, value: row.text, "aria-label": `${$("texts-language").value} for ${row.en}` });
    box.onchange = async () => {
      await attempt(() => call("/api/making/texts/correct", { project: $("texts-project").value, language: $("texts-language").value, key: row.key, text: box.value }));
      await showTexts();
    };
    return el("li", {}, el("div", {}, el("strong", {}, row.en), el("span", { className: "hint" }, row.where), box, el("span", { className: "problem" }, row.problem)));
  };
  const showTexts = async () => {
    const t = now.texts;
    if (!t || !t.translated) return;
    const query = new URLSearchParams({ project: $("texts-project").value, language: $("texts-language").value, from, show: $("texts-problems").checked ? "problems" : "" });
    const page = await call(`/api/making/texts?${query}`);
    if ($("texts-list").contains(document.activeElement)) return;
    keyed($("texts-list"), page.rows, (r) => `${r.key}\n${$("texts-language").value}\n${r.text}\n${r.problem}`, textRow);
    from = page.from;
    setText($("texts-count"), page.total ? `${from + 1} to ${from + page.rows.length} of ${page.total}` : "Nothing to show.");
    $("texts-before").disabled = from === 0;
    $("texts-after").disabled = from + page.rows.length >= page.total;
  };
  const cost = () => {
    const t = now.texts, names = chosen();
    if (!t) return { n: 0, words: "" };
    const n = Math.max(0, ...names.map((name) => t.each[name][0])), cents = names.reduce((sum, name) => sum + t.each[name][1], 0);
    return { n, words: n ? `${count(n, "text")}, about ${count(cents, "cent")} of Claude.` : "" };
  };
  const costShown = () => {
    const { n, words } = cost();
    setText($("texts-go"), n ? `Translate ${count(n, "text")}` : "Translate");
    $("texts-go").disabled = !n || !now.claude || !!now.busy;
    setText($("texts-state"), [`${count(now.texts.count, "text")} in ${now.texts.project}.`, words, now.claude ? "" : "Translating needs a Claude key, under Settings."].filter(Boolean).join(" "));
  };
  const showWords = async () => {
    const t = now.texts;
    $("texts-some").hidden = !t;
    if (!t) return setText($("texts-state"), "");
    if (changed($("texts-languages"), now.languages)) {
      $("texts-languages").replaceChildren($("texts-languages").querySelector("legend"), ...now.languages.map((name) => el("label", { className: "switch" },
        el("input", { type: "checkbox", value: name, checked: t.chosen.length ? t.chosen.includes(name) : name === "Greek", onchange: costShown }), el("span", {}, name))));
    }
    if (document.activeElement !== $("texts-glossary") && changed($("texts-glossary"), [t.project, t.glossary])) $("texts-glossary").value = t.glossary;
    costShown();
    options($("texts-language"), t.chosen.length ? t.chosen : ["Greek"]);
    $("texts-done").hidden = !t.translated;
    $("texts-download").href = `/texts.csv?${new URLSearchParams({ project: $("texts-project").value })}`;
    if (changed($("texts-list"), [t.version, $("texts-language").value, from, $("texts-problems").checked, now.busy])) await showTexts();
  };

  // ---- balance ----
  const bars = (title, rows, total) => (rows.length ? [el("tr", {}, el("th", { colSpan: 3 }, title)),
    ...rows.map(([name, n]) => el("tr", {}, el("td", {}, name), el("td", {}, el("progress", { max: total, value: n, "aria-label": `${name}: ${n}` })), el("td", {}, n)))] : []);
  const result = (r) => {
    const lost = r.n - r.wins - r.timeouts;
    const notes = [r.n < 10 && r.n ? "Too few runs to say much." : "",
      r.time.length ? `A won run takes about ${r.time[0]} seconds (${r.time[1]} to ${r.time[2]}).` : "",
      { easier: "Easier than the time before.", harder: "Harder than the time before.", same: "No clear change since the time before." }[r.change] || "", r.why].filter(Boolean).join(" ");
    return el("li", {}, el("div", {}, el("strong", {}, `${r.game}${r.level ? `, ${r.level}` : ""}, ${r.at}`),
      el("span", { className: "hint" }, r.n ? `Won ${r.wins} of ${count(r.n, "run")}: most likely between ${r.low} and ${r.high} percent. ${notes}` : `No result. ${r.why}`),
      r.n ? el("table", { className: "counts" }, ...bars("Runs", [["won", r.wins], ["lost", lost], ["ran out of time", r.timeouts]], r.n), ...bars("Lost to", r.losses, lost), ...bars("Where (x, y, z)", r.places, lost),
        ...(r.values.length ? [el("tr", {}, el("th", { colSpan: 3 }, "Your numbers, middle (lowest to highest)")), ...r.values.map(([n, m, low, high]) => el("tr", {}, el("td", {}, n), el("td", { colSpan: 2 }, `${m} (${low} to ${high})`)))] : [])) : null));
  };
  const showBalance = () => {
    const b = now.balance;
    if (changed($("balance-form"), b.setup) && !$("balance-form").contains(document.activeElement)) {
      $("balance-exe").value = b.setup.exe;
      $("balance-level").value = b.setup.level;
      $("balance-runs").value = b.setup.runs;
      $("balance-minutes").value = b.setup.minutes;
    }
    if (changed($("balance-games"), b.games)) $("balance-games").replaceChildren(...b.games.map((g) => el("option", { value: g })));
    setText($("balance-state"), b.now ? `Testing ${b.now.game}: ${b.now.done} of ${b.now.runs} runs done.` : b.waiting ? "Waiting until nobody is here." : "");
    $("balance-stop").hidden = !b.now && !b.waiting;
    $("balance-night").disabled = $("balance-now").disabled = !b.setup.exe || !!b.now;
    if (changed($("balance-results"), b.results)) $("balance-results").replaceChildren(...b.results.map(result));
  };

  const load = async () => {
    const project = $("texts-project").value;
    now = await call(`/api/making${project ? `?${new URLSearchParams({ project })}` : ""}`);
    for (const id of ["broke-project", "missing-project", "texts-project"]) options($(id), now.projects, (n) => n, now.current);
    showBroke(now.broke);
    showScene(now.scene);
    await showWords();
    showBalance();
    for (const id of ["broke-go", "broke-slow", "missing-go", "texts-find"]) $(id).disabled = !!now.busy || !now.projects.length;
    if (now.busy) setText($(now.busy.startsWith("checking") ? "missing-answer" : now.busy.startsWith("looking at") ? "broke-answer" : "texts-state"), `I'm ${now.busy}.`);
    else if (running && now.trouble) notice(now.trouble);
    if (running && !now.busy) delete $("texts-list").shown;
    running = !!now.busy;
    for (const id of ["missing", "translate", "balance"]) $(id).hidden = false;
    if (now.busy || now.balance.now) soon();
  };
  let timer = 0;
  const soon = () => {
    clearTimeout(timer);
    timer = setTimeout(() => (document.hidden || $("broke").closest(".group").hidden ? null : again()), 1500);
  };
  const again = part("broke", load, 15);

  $("broke-go").onclick = () => post("/api/making/broke", { project: $("broke-project").value, since: $("broke-since").value });
  $("broke-slow").onclick = () => post("/api/making/broke", { project: $("broke-project").value, since: $("broke-since").value, about: "slow" });
  $("broke-works").onclick = () => post("/api/making/works", {});
  $("broke-explain").onclick = async () => {
    setText($("broke-explained"), "Asking Claude.");
    try {
      setText($("broke-explained"), (await call("/api/making/explain", {})).explanation);
    } catch (error) {
      setText($("broke-explained"), error.message);
    }
  };
  $("missing-go").onclick = () => post("/api/making/check", { project: $("missing-project").value });
  $("texts-find").onclick = () => post("/api/making/texts/find", { project: $("texts-project").value });
  $("texts-project").onchange = () => { from = 0; delete $("texts-languages").shown; again(); };
  $("texts-glossary").onchange = () => post("/api/making/texts/glossary", { project: $("texts-project").value, text: $("texts-glossary").value });
  $("texts-go").onclick = async () => {
    const data = { project: $("texts-project").value, languages: chosen() }, { n, words } = cost();
    if (n <= now.ask_above) return post("/api/making/texts/translate", data);
    if (await confirmFirst("Translate them all?", words, "Translate", () => call("/api/making/texts/translate", { ...data, sure: true }))) await again();
  };
  for (const id of ["texts-language", "texts-problems"]) $(id).onchange = () => { from = 0; showTexts().catch((error) => notice(error.message)); };
  $("texts-before").onclick = () => { from = Math.max(0, from - 50); showTexts().catch((error) => notice(error.message)); };
  $("texts-after").onclick = () => { from += 50; showTexts().catch((error) => notice(error.message)); };
  $("texts-write").onclick = () => attempt(() => call("/api/making/texts/write", { project: $("texts-project").value }));
  $("balance-helper").onclick = () => attempt(() => call("/api/making/balance/helper", {}));
  $("balance-form").onsubmit = async (event) => {
    event.preventDefault();
    const data = { exe: $("balance-exe").value, level: $("balance-level").value, runs: $("balance-runs").valueAsNumber, minutes: $("balance-minutes").valueAsNumber };
    if (await attempt(async () => { await call("/api/making/balance/setup", data); return { text: "Saved." }; })) await again();
  };
  $("balance-night").onclick = () => post("/api/making/balance/run", {});
  $("balance-now").onclick = () => post("/api/making/balance/run", { now: true });
  $("balance-stop").onclick = () => post("/api/making/balance/cancel", {});
}
