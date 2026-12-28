"use strict";
{
  const sections = ["hand-over", "follow-me", "one-answers", "safe-copy"];
  let state = null, speakers = [], asked = false;

  const load = async () => {
    state = await call("/api/nearby");
    if (!state.ready) throw new Error("");
    const { friends, follow, copy, sending } = state, own = friends.filter((f) => f.own), linked = state.on && friends.length > 0;
    sections.forEach((id) => { $(id).hidden = false; });
    document.querySelectorAll(".needs-link").forEach((node) => { node.hidden = !linked; });
    document.querySelectorAll(".no-link").forEach((node) => { node.hidden = linked; });

    // pages and files
    choices($("hand-to"), friends.map((f) => [f.id, sentence(f.called)]));
    $("hand-tabs").hidden = !state.tabs;
    switches($("hand-from"), "receive", (f) => `Take pages and files from ${f.own ? the(f.called) : f.name}`);
    $("hand-going").hidden = !sending;
    if (sending) setText($("hand-going-words"), `${sending.name} to ${sending.to}: ${sending.percent} percent`);

    // follow me
    $("follow-on").checked = follow.on;
    setText($("follow-hint"), !follow.owner ? "First tell me whose face is yours, in Settings, under People I know." : !follow.spotify ? "For music, connect Spotify in Settings first." : "");
    $("follow-call").hidden = !(follow.call && own.length);
    setText($("follow-call-words"), `You're on a call with ${follow.call}.`);
    choices($("follow-call-to"), own.map((f) => [f.id, sentence(f.called)]));
    $("follow-call-here").hidden = Boolean(follow.call) || !own.length;
    keyed($("follow-rooms"), follow.rooms, (r) => r.name, roomRow, fillRoom);
    if (follow.spotify && !asked) {
      asked = true;
      call("/api/nearby/speakers").then((found) => { speakers = found.speakers; $("follow-rooms").querySelectorAll("li").forEach((node) => fillRoom(node, node.item)); }).catch(() => {});
    }

    // only the nearest answers
    switches($("one-list"), "one", (f) => `Only the nearest answers: this computer or ${f.own ? the(f.called) : `${f.name}'s`}`, (f) => (f.one && f.agreed === false ? "This still has to be switched on there too." : ""));

    // the safe copy
    setText($("copy-state"), copy.doing || (copy.on ? copy.words : "You have no safe copy yet."));
    setText($("copy-problem"), copy.on && copy.problem && copy.problem !== copy.words && !copy.doing ? copy.problem : "");
    choices($("copy-to"), friends.map((f) => [f.id, sentence(f.called)]));
    setText($("copy-begin"), copy.on ? "Choose this one and get new words" : "Start");
    $("copy-now").hidden = $("copy-stop").hidden = !copy.on;
    switches($("keep-for"), "keep", (f) => `Keep a safe copy for ${f.own ? the(f.called) : f.name}`);
    choices($("keep-limit"), state.sizes.map((n) => [n, n < 1000 ? `${n} MB` : `${n / 1000} GB`]), state.limit);
    keyed($("kept-list"), state.kept, (k) => k.key, (k) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      button("Delete", async () => { if (await confirmFirst(`Delete the safe copy of ${k.name}?`, "They can't bring it back then.", "Delete", () => call("/api/nearby/kept", { remove: k.key }))) again(); }, { className: "danger", "aria-label": `Delete the copy of ${k.name}` })),
    (node, k) => { setText(node.querySelector("strong"), sentence(k.name)); setText(node.querySelector(".hint"), `${k.made ? `From ${k.made}, ` : ""}${k.size} MB. I can't read it.`); });
  };

  /** Fill a list to choose from, and keep what is chosen. */
  function choices(select, rows, value = select.value) {
    if (document.activeElement === select) return;
    const as = JSON.stringify(rows);
    if (select.dataset.rows !== as) {
      select.dataset.rows = as;
      select.replaceChildren(...rows.map(([key, words]) => el("option", { value: key }, words)));
    }
    if (rows.some(([key]) => String(key) === String(value))) select.value = value;
  }

  /** A switch for each friend. */
  function switches(list, key, words, hint = () => "") {
    keyed(list, state.friends, (f) => f.id, (f) => el("li", {}, el("div", {}, el("label", { className: "switch" }, el("input", { type: "checkbox", onchange: async (event) => {
      await attempt(() => call("/api/nearby/share", { friend: f.id, [key]: event.target.checked }));
      again();
    } }), el("span")), el("span", { className: "hint" }))),
    (node, f) => { node.querySelector("input").checked = f[key]; setText(node.querySelector(".switch span"), words(f)); setText(node.querySelector(".hint"), hint(f)); });
  }

  /** Do something and show its answer next to where it was asked. */
  const answer = async (where, path, data) => {
    setText($(where), "One moment");
    try {
      setText($(where), (await call(path, data)).text || "");
    } catch (error) {
      setText($(where), error.message);
    }
    again();
  };

  // ---- pages and files ------------------------------------------------------------------------------------

  $("hand-page").onsubmit = (event) => {
    event.preventDefault();
    answer("hand-result", "/api/nearby/page", { friend: $("hand-to").value, url: $("hand-url").value });
    $("hand-url").value = "";
  };
  $("hand-tabs").onclick = () => answer("hand-result", "/api/nearby/page", { friend: $("hand-to").value, tabs: true });
  const sendFile = async (name) => {
    const friend = $("hand-to").value, to = $("hand-to").selectedOptions[0]?.textContent;
    setText($("hand-result"), "");
    try {
      const { file } = await call("/api/nearby/file", { friend, name });
      let said = "";
      if (await openDialog({ title: `Send ${file}?`, body: [el("p", {}, `It goes to ${to}.`)], submit: "Send", run: async () => { said = (await call("/api/nearby/file", { friend, name, sure: file })).text; } })) setText($("hand-result"), said || "It changed in the meantime. Try again.");
    } catch (error) {
      setText($("hand-result"), error.message);
    }
    again();
  };
  $("hand-file").onsubmit = (event) => { event.preventDefault(); sendFile($("hand-name").value); };
  $("hand-newest").onclick = () => sendFile("");
  $("hand-stop").onclick = async () => { await attempt(() => call("/api/nearby/stop", {})); again(); };

  // ---- follow me --------------------------------------------------------------------------------------------

  const setRoom = async (data) => { await attempt(() => call("/api/nearby/follow", data)); again(); };
  function roomRow(r) {
    const speaker = el("select", { "aria-label": `Speaker in the ${r.name}`, onchange: () => setRoom({ room: r.name, speaker: speaker.value }) });
    const voice = el("select", { "aria-label": `Computer that speaks in the ${r.name}`, onchange: () => setRoom({ room: r.name, voice: voice.value }) });
    return el("li", { className: "lamp" }, el("div", {}, el("strong", {}, sentence(r.name))), el("div", { className: "row tight" }, speaker, voice, button("Play here", () => answer("follow-result", "/api/nearby/music", { room: r.name }), { "aria-label": `Play the music in the ${r.name}` })));
  }
  function fillRoom(node, r) {
    const [speaker, voice] = node.querySelectorAll("select"), names = [...new Set([...speakers, r.speaker].filter((n) => n && n !== "here"))];
    choices(speaker, [["", "No music speaker"], ["here", "Music: this computer"], ...names.map((n) => [n, `Music: ${n}`])], r.speaker);
    const own = state.friends.filter((f) => f.own);
    choices(voice, [["here", "I speak: this computer"], ...own.map((f) => [f.id, `I speak: ${f.called}`])], r.voice);
    voice.hidden = !own.length;
    node.querySelector("button").hidden = !r.speaker || !state.follow.spotify;
  }
  $("follow-on").onchange = () => setRoom({ on: $("follow-on").checked });
  $("follow-add").onsubmit = (event) => {
    event.preventDefault();
    setRoom({ room: $("follow-room").value, speaker: "here" });
    $("follow-room").value = "";
  };
  $("follow-call-go").onclick = () => answer("follow-result", "/api/nearby/call", { to: $("follow-call-to").value });
  $("follow-call-here").onclick = () => answer("follow-result", "/api/nearby/call", { to: "here" });

  // ---- the safe copy --------------------------------------------------------------------------------------------

  const field = (id, words, props = {}) => [el("label", { htmlFor: id }, words), el("input", { id, required: true, autocomplete: "off", autocapitalize: "none", spellcheck: false, maxLength: 20, ...props })];
  $("copy-begin").onclick = async () => {
    const friend = $("copy-to").value;
    if (state.copy.on && !(await confirmFirst("Get new words?", "Your old words stop working, and the copy they open is deleted.", "Go on", () => {}))) return;
    let words;
    try {
      ({ words } = await call("/api/nearby/copy", { do: "begin", friend }));
    } catch (error) { notice(error.message); return; }
    const third = field("copy-third", "Word 3"), last = field("copy-last", "Word 24");
    if (!(await openDialog({ title: "Write these 24 words on paper", wide: true, submit: "I wrote them down", body: [
      el("p", {}, "They are the only way to open your safe copy. I show them this once. Keep the paper somewhere else than this computer, and give the words to nobody."),
      el("ol", { className: "words" }, ...words.map((w) => el("li", {}, w)))] }))) return;
    if (await openDialog({ title: "Two words from your paper", submit: "Done", body: [el("div", { className: "fields" }, ...third, ...last)],
      run: () => call("/api/nearby/copy", { do: "confirm", third: third[1].value, last: last[1].value }) })) again();
  };
  $("copy-now").onclick = async () => { await attempt(() => call("/api/nearby/copy", { do: "now" })); setTimeout(again, 1500); };
  $("copy-stop").onclick = async () => {
    if (await confirmFirst("Stop the safe copy?", "The copy over there is deleted too, and your words are of no use then.", "Stop and delete", () => call("/api/nearby/copy", { do: "stop" }))) again();
  };
  $("copy-back").onclick = async () => {
    const friend = $("copy-to").value, words = el("textarea", { id: "copy-words", rows: 5, required: true, autocomplete: "off", autocapitalize: "none", spellcheck: false });
    let found = [];
    if (!(await openDialog({ title: `Bring it back from ${$("copy-to").selectedOptions[0]?.textContent}`, submit: "Look for my copy", body: [el("div", { className: "fields" }, el("label", { htmlFor: "copy-words" }, "Your 24 words, in order"), words)],
      run: async () => { found = (await call("/api/nearby/copy", { do: "look", friend, words: words.value })).copies; } }))) return;
    const which = el("select", { id: "copy-which" }, ...found.map((c) => el("option", { value: c.id }, `${c.made}, ${c.size} MB`)));
    if (await openDialog({ title: "Bring this memory back?", submit: "Bring it back", danger: true, body: [el("div", { className: "fields" }, el("label", { htmlFor: "copy-which" }, "Copy from"), which),
      el("p", {}, "It takes the place of what I remember now. What is here now is kept in a folder next to it. I start again when it's ready.")],
      run: () => call("/api/nearby/copy", { do: "back", friend, words: words.value, id: which.value }) })) again();
  };
  $("keep-limit").onchange = async () => { await attempt(() => call("/api/nearby/kept", { limit: Number($("keep-limit").value) })); $("keep-limit").blur(); again(); };

  const again = part("hand-over", load, 5);
}
