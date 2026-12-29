"use strict";
{
  const copyText = (title, path) => attempt(async () => {
    const { text } = await call(path);
    return copyWords(title, text);
  });
  const copyWords = async (title, text) => {
    try {
      await navigator.clipboard.writeText(text);
      return { text: "Copied." };
    } catch {        // some browsers only allow it on a page with https
      const area = el("textarea", { value: text, rows: 12, readOnly: true, "aria-label": title });
      openDialog({ title, wide: true, submit: null, cancel: "Close", body: [area] });
      area.select();
    }
  };
  const chooseFriend = (title, words, friends, submit, run, ...more) => {
    const who = el("select", { "aria-label": "Friend" }, ...friends.map((f) => el("option", { value: f.id }, f.called)));
    return openDialog({ title, submit, body: [el("p", {}, words), who, ...more], run: () => run(who.value) });
  };
  const options = (select, names, words = (n) => n) => {
    const now = JSON.stringify(names), before = select.value;
    if (select.shown === now) return;
    select.shown = now;
    select.replaceChildren(...names.map((n) => el("option", { value: n }, words(n))));
    if (names.includes(before)) select.value = before;
  };
  /** Only draws an item again when something about it is different, so that nothing loses focus or closes. */
  const changed = (node, item) => {
    const now = JSON.stringify(item);
    if (node.shown === now) return false;
    node.shown = now;
    return true;
  };

  // ---- clips ----
  const watchClip = (id, title) => attempt(async () => {
    const response = await fetch("/clip.mp4?id=" + id), film = await response.blob();
    if (!response.ok || !film.size) throw new Error("That video isn't there any more.");
    const address = URL.createObjectURL(film);
    const video = el("video", { src: address, controls: true, autoplay: true, playsInline: true, className: "large" });
    openDialog({ title, wide: true, submit: null, cancel: "Close", body: [video] }).then(() => { video.pause(); URL.revokeObjectURL(address); });
  });
  let friends = [];
  const clips = part("clips", async () => {
    const now = await call("/api/clips");
    friends = now.friends;
    $("clips-on").checked = now.on;
    $("clips-on").disabled = !now.possible;
    $("clips-sound").checked = now.sound;
    $("clips-sound").closest("label").hidden = $("clips-make").hidden = !now.on;
    setText($("clips-state"), !now.possible ? "I can only record games on Windows." : now.downloading !== null ? `Downloading, ${now.downloading} percent.`
      : now.state + (now.deaf ? " I can't record the sound just now." : "") + (now.bright ? " This screen is set to HDR, so the colours of a clip can look too bright." : ""));
    keyed($("clips-list"), now.clips, (c) => c.id, (c) => el("li", {}, el("img", { alt: "", className: "spot", hidden: !c.picture, src: c.picture ? picturePath(c.picture) : null }),
      el("div", {}, el("strong", {}, c.game), el("span", { className: "hint" }, `${c.when}, ${count(c.seconds, "second")}, ${c.size} MB`)),
      el("div", { className: "row tight" }, button("Play", () => watchClip(c.id, c.name), { "aria-label": `Play ${c.name}` }),
        button("Show in folder", () => attempt(() => call("/api/clips/show", { id: c.id }))),
        button("Send", () => chooseFriend("Send this clip", `${c.name}. The sound can have your music or the voices of a call in it.`, friends, "Send", async (friend) => notice((await call("/api/clips/send", { id: c.id, friend })).text)), { className: "send" }),
        button("Delete", async () => { if (await confirmFirst("Delete this clip?", `${c.name} is deleted from your Videos folder too.`, "Delete", () => call("/api/clips/remove", { id: c.id }))) clips(); },
          { className: "danger", "aria-label": `Delete ${c.name}` }))), (node) => { node.querySelector(".send").hidden = !friends.length; });
  }, 3);
  $("clips-on").onchange = async (event) => { await attempt(() => call("/api/clips/on", { on: event.target.checked })); clips(); };
  $("clips-sound").onchange = async (event) => { await attempt(() => call("/api/clips/on", { sound: event.target.checked })); clips(); };
  $("clips-make").onclick = async (event) => {
    event.target.disabled = true;
    await attempt(() => call("/api/clips/make", {}));
    event.target.disabled = false;
    clips();
  };

  // ---- bugs ----
  let shownBugs = [];
  const editBug = (b) => {
    const words = el("textarea", { value: b.words, rows: 3, maxLength: 500, "aria-label": "What's wrong" });
    openDialog({ title: `Bug ${b.n}`, body: [words], run: () => call("/api/bugs/change", { id: b.id, words: words.value }) }).then(() => bugs());
  };
  const drawBug = (node, b) => {
    if (!changed(node, b)) return;
    const errors = b.errors.length && el("details", {}, el("summary", {}, `${count(b.errors.length, "message")} from Unity`), el("ul", {}, ...b.errors.map((e) => el("li", {}, e))));
    const picture = b.picture && el("button", { type: "button", className: "kept", "aria-label": `Picture of ${b.title}`, onclick: () => viewPicture(picturePath(b.picture), b.title) }, el("img", { alt: "", src: picturePath(b.picture) }));
    node.replaceChildren(...[el("h3", {}, b.title), el("p", { className: "hint" }, [`Bug ${b.n}`, b.project, b.when, b.open ? "" : "fixed"].filter(Boolean).join(", ")), picture, errors,
      el("div", { className: "row" }, b.clip > 0 && button("Play the video", () => watchClip(b.clip, b.title)),
        button(b.open ? "Fixed" : "Open again", async () => { await attempt(() => call("/api/bugs/change", { id: b.id, fixed: b.open })); bugs(); }),
        button("Edit", () => editBug(b), { "aria-label": `Edit ${b.title}` }), button("Copy as text", () => copyText("Copy the bug", "/api/bugs/text?ids=" + b.id)),
        button("Delete", async () => { if (await confirmFirst("Delete this bug?", b.clip ? "Its video is deleted too." : `${b.title}.`, "Delete", () => call("/api/bugs/remove", { id: b.id }))) bugs(); },
          { className: "danger", "aria-label": `Delete ${b.title}` }))].filter(Boolean));
  };
  const bugs = part("bugs", async () => {
    const now = await call("/api/bugs"), all = "all of them";
    options($("bug-project"), [all, ...now.projects], (p) => p || "no project");
    const project = $("bug-project").value, how = $("bug-open").value;
    shownBugs = now.bugs.filter((b) => (project === all || b.project === project) && (how === "all" || b.open === (how === "open")));
    $("bug-filter").hidden = !now.bugs.length;
    $("bug-copy").disabled = !shownBugs.length;
    $("bug-none").hidden = !now.bugs.length || shownBugs.length > 0;
    keyed($("bug-list"), shownBugs, (b) => b.id, () => el("article", { className: "meeting" }), drawBug);
  }, 5);
  $("bug-project").onchange = $("bug-open").onchange = () => bugs();
  $("bug-copy").onclick = () => copyText("Copy the bugs", "/api/bugs/text?ids=" + shownBugs.map((b) => b.id).join(","));
  $("bug-form").onsubmit = async (event) => {
    event.preventDefault();
    if (await attempt(() => call("/api/bugs/add", { words: $("bug-words").value }))) $("bug-form").reset();
    bugs();
  };

  // ---- play tests ----
  let running = false, linked = [];
  const sendTest = (t) => {
    const choose = t.friend ? [t.friend].map((f) => ({ ...f, called: f.name })) : linked;
    const said = t.lines.filter((l) => l.kind === "said");
    const what = `This goes over: the times and lines of this report${t.stills.length ? `, ${count(t.stills.length, "picture")} of the game` : ""}${said.length ? ", and what was said:" : "."}`;
    return chooseFriend("Send the report?", what, choose, "Send", async (friend) => notice((await call("/api/playtest/send", { id: t.id, friend })).text),
      said.length > 0 && el("ul", {}, ...said.map((l) => el("li", {}, l.words)))).then(() => tests());
  };
  const drawTest = (node, given) => {
    const { t, key, friendly } = given;
    if (!changed(node, given)) return;
    const line = (l, n) => el("li", {}, el("div", {}, el("strong", {}, l.at), el("span", { className: "hint" }, l.words)),
      t.mine && !t.sent && button("Take out", async () => { await attempt(() => call("/api/playtest/line", { id: t.id, line: n, words: l.words })); tests(); }, { "aria-label": `Take out: ${l.words}` }));
    const stills = t.stills.map((s) => el("button", { type: "button", className: "kept small", "aria-label": `The game at ${s.at}`, onclick: () => viewPicture(picturePath(s.picture), `At ${s.at}`) },
      el("img", { alt: "", src: picturePath(s.picture) })));
    const open = node.querySelector("details")?.open;
    node.replaceChildren(...[el("h3", {}, t.title), el("p", { className: "hint" }, t.when + (t.sent ? `, sent to ${t.sent}` : "")), el("p", {}, t.words), t.summary && el("p", { className: "notes" }, t.summary),
      t.scenes.length > 0 && el("ul", {}, ...t.scenes.map((s) => el("li", {}, s))), stills.length > 0 && el("div", { className: "row" }, ...stills),
      el("details", { open: Boolean(open) }, el("summary", {}, `What happened, ${count(t.lines.length, "line")}`), el("ul", { className: "lines" }, ...t.lines.map(line))),
      el("div", { className: "row" }, t.mine && !t.sent && (t.friend || friendly) && button(t.friend ? `Send to ${t.friend.name}` : "Send to a friend", () => sendTest(t)),
        key && !t.summary && button("Sum it up", async (event) => { event.target.disabled = true; await attempt(() => call("/api/playtest/summary", { id: t.id })); event.target.disabled = false; tests(); }),
        button("Copy as text", () => copyText("Copy the report", "/api/playtest/text?id=" + t.id)),
        button("Delete", async () => { if (await confirmFirst("Delete this report?", `${t.title}, ${t.when}. It can't be brought back.`, "Delete", () => call("/api/playtest/remove", { id: t.id }))) tests(); },
          { className: "danger", "aria-label": `Delete ${t.title}` }))].filter(Boolean));
  };
  const tests = part("playtests", async () => {
    const now = await call("/api/playtests");
    running = now.running !== null;
    linked = now.friends;
    setText($("playtest-go"), running ? "Stop the play test" : "Start a play test");
    $("playtest-ask").hidden = !linked.length;
    $("playtest-words").closest("label").hidden = running;
    setText($("playtest-now"), !running ? "" : now.running.waiting ? `Waiting for ${now.running.game || "a game"}.` : `${now.running.game} is being played.`);
    $("playtest-asked").hidden = !now.asked;
    if (now.asked) setText($("playtest-question"), `${now.asked.name} would like to see how you play ${now.asked.game}.`);
    keyed($("playtest-list"), now.tests.map((t) => ({ t, key: now.key, friendly: linked.length > 0 })), (g) => g.t.id, () => el("article", { className: "meeting" }), drawTest);
  }, 4);
  const test = async (path, data) => { await attempt(() => call(path, data)); tests(); };
  $("playtest-go").onclick = () => (running ? test("/api/playtest/stop", {}) : test("/api/playtest/start", { words: $("playtest-words").checked }));
  $("playtest-yes").onclick = () => test("/api/playtest/answer", { yes: true, words: $("playtest-words").checked });
  $("playtest-no").onclick = () => test("/api/playtest/answer", { yes: false });
  $("playtest-ask").onclick = () => {
    const game = el("input", { maxLength: 60, required: true, placeholder: "Cheese Game", "aria-label": "Game" });
    chooseFriend("Ask a friend to play", "They need the game on their computer. They say yes or no first, and see the report before it's sent.", linked, "Ask",
      async (friend) => notice((await call("/api/playtest/ask", { friend, game: game.value })).text), game);
  };
  $("playtest-script").onclick = () => attempt(async () => copyWords("Copy the script", await (await fetch("/CheddarPlaytest.cs")).text()));

  // ---- the devlog ----
  const editLog = (d) => {
    const title = el("input", { value: d.title, maxLength: 120, "aria-label": "Title" }), words = el("textarea", { value: d.text, rows: 14, maxLength: 8000, "aria-label": "Text" });
    openDialog({ title: "Edit the devlog", wide: true, body: [title, words], run: () => call("/api/devlog/change", { id: d.id, title: title.value, text: words.value }) }).then(() => logs());
  };
  const drawLog = (node, d) => {
    if (!changed(node, d)) return;
    node.replaceChildren(...[el("h3", {}, d.title), el("p", { className: "hint" }, d.when), el("p", { className: "notes" }, d.text),
      d.draft && el("details", {}, el("summary", {}, "What it was made from"), el("p", { className: "notes" }, d.facts)),
      d.clips.length > 0 && el("p", { className: "hint" }, "Clips that could go with it:"), d.clips.length > 0 && el("div", { className: "row" }, ...d.clips.map((c) => button(c.name, () => watchClip(c.id, c.name)))),
      el("div", { className: "row" }, button("Edit", () => editLog(d)), button("Copy", () => attempt(() => copyWords("Copy the devlog", `${d.title}\n\n${d.text}`))),
        button("Delete", async () => { if (await confirmFirst("Delete this devlog?", `${d.title}.`, "Delete", () => call("/api/devlog/remove", { id: d.id }))) logs(); }, { className: "danger", "aria-label": `Delete ${d.title}` }))].filter(Boolean));
  };
  let language = "";
  const logs = part("devlogs", async () => {
    const now = await call("/api/devlogs");
    options($("devlog-project"), now.projects);
    if (!language) $("devlog-language").value = language = now.language;
    $("devlog-go").disabled = now.busy || !now.projects.length;
    setText($("devlog-how"), now.busy ? "I'm writing." : !now.projects.length ? "I don't know a project yet. Open yours once in Unity Hub."
      : now.key ? "The facts go to Claude once, which writes the draft. I never post anything." : "Without a Claude key you get the list of facts. I never post anything.");
    keyed($("devlog-list"), now.devlogs, (d) => d.id, () => el("article", { className: "meeting" }), drawLog);
  }, 5);
  $("devlog-form").onsubmit = async (event) => {
    event.preventDefault();
    await attempt(() => call("/api/devlog/write", { project: $("devlog-project").value, days: $("devlog-days").value, language: $("devlog-language").value }));
    logs();
  };
}
