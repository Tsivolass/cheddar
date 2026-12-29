"use strict";
{
  // -- the board
  const change = async (path, data) => { await attempt(() => call(path, data)); again(); };
  const one = () => {
    const node = el("div", {}, el("h3"), el("p", { className: "hint trouble" }), el("ul", { className: "lines" }), el("div", { className: "row" }, el("strong"), button("We're even", () => change("/api/board/even", { person: node.item.id }))));
    return node;
  };
  const kinds = () => {
    const kind = $("board-kind").value;
    const name = $("board-with").selectedOptions[0]?.textContent ?? "";
    $("board-day-row").hidden = kind !== "note";
    $("board-price-row").hidden = kind !== "owe";
    $("board-who-row").hidden = kind === "note";
    setText($("board-who-name"), kind === "owe" ? "Who gets it back" : "Who brings it");
    const chosen = $("board-who").value || "me";
    $("board-who").replaceChildren(el("option", { value: "me" }, "I do"), el("option", { value: "them" }, name));
    $("board-who").value = chosen;
  };

  const again = part("our-board", async () => {
    const { boards, why } = await call("/api/board");
    setText($("board-why"), why);
    $("board-why").hidden = !why;
    $("board-form").hidden = !boards.length;
    keyed($("board-all"), boards, (b) => b.id, one, (node, b) => {
      node.item = b;
      setText(node.querySelector("h3"), `With ${b.name}`);
      setText(node.querySelector(".trouble"), b.trouble || (b.rows.length ? "" : "Nothing on it yet."));
      node.querySelector(".trouble").hidden = !b.trouble && !!b.rows.length;
      setText(node.querySelector(".row:last-child strong"), b.balance);
      node.lastElementChild.hidden = !b.balance;
      node.lastElementChild.querySelector("button").hidden = b.even;
      keyed(node.querySelector("ul"), b.rows, (r) => r.key, (r) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
        el("div", { className: "row" }, button("Take off", () => change("/api/board/off", { key: r.key }), { "aria-label": `Take off ${r.words}` }))), (line, r) => {
        setText(line.querySelector("strong"), r.words);
        setText(line.querySelector(".hint"), r.hint + (r.over ? ", over" : ""));
      });
    });
    const names = boards.map((b) => b.id + b.name).join();
    if ($("board-with").dataset.names !== names) {
      $("board-with").replaceChildren(...boards.map((b) => el("option", { value: b.id }, b.name)));
      $("board-with").dataset.names = names;
      kinds();
    }
    $("board-with-row").hidden = boards.length < 2;
  }, 10);
  $("board-kind").onchange = $("board-with").onchange = kinds;
  $("board-form").onsubmit = async (event) => {
    event.preventDefault();
    const data = { person: $("board-with").value, kind: $("board-kind").value, words: $("board-words").value, day: $("board-day").value, price: $("board-price").value, who: $("board-who").value };
    if (await attempt(() => call("/api/board", data))) for (const id of ["board-words", "board-day", "board-price"]) $(id).value = "";
    again();
  };

  // -- the film
  const act = async (path, data) => {
    let answer;
    await attempt(async () => { answer = await call(path, data); });
    if (answer?.words) notice(answer.words);
    look();
  };
  const look = part("film", async () => {
    const { now, friends } = await call("/api/film");
    const name = now?.name;
    const title = now?.title || "a film";
    setText($("film-now"), !now ? "" : now.phase === "asked" ? `Asking ${name}` : now.phase === "on" ? `${sentence(title)} with ${name}, ${now.playing ? "playing" : "paused"}${now.at && ` at ${now.at}`}.` : now.ready ? `Waiting for ${name}.` : `Put ${title} on, then press the button.`);
    $("film-now").hidden = $("film-doing").hidden = !now;
    $("film-form").hidden = !!now || !friends.length;
    if (now) {
      const on = now.phase === "on";
      $("film-ready").hidden = on || now.phase === "asked" || now.ready;
      $("film-play").hidden = !on;
      $("film-back").hidden = $("film-on").hidden = !on || !now.movable;
      $("film-play").dataset.what = now.playing ? "pause" : "play";
      setText($("film-play"), now.playing ? "Pause" : "Play");
    }
    const names = friends.map((f) => f.id + f.name).join();
    if ($("film-friend").dataset.names !== names) {
      $("film-friend").replaceChildren(...friends.map((f) => el("option", { value: f.id }, f.name)));
      $("film-friend").dataset.names = names;
    }
    if (!now && !friends.length) { $("film-now").hidden = false; setText($("film-now"), "First switch on Do things together for a friend, on the Settings page."); }
  }, 2);
  $("film-form").onsubmit = (event) => { event.preventDefault(); act("/api/film/ask", { friend: $("film-friend").value, title: $("film-title").value, page: $("film-page").value }); };
  for (const [id, data] of Object.entries({ "film-ready": { what: "ready" }, "film-stop": { what: "stop" }, "film-back": { what: "jump", by: -30 }, "film-on": { what: "jump", by: 30 } })) $(id).onclick = () => act("/api/film/do", data);
  $("film-play").onclick = () => act("/api/film/do", { what: $("film-play").dataset.what });
}
