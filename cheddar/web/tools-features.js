"use strict";
{
  const STATES = { ready: "Ready", off: "Off", needs: "Needs something" };
  let topics = [], shown = "";

  const draw = () => {
    const words = $("features-find").value.toLowerCase().split(/\s+/).filter(Boolean);
    const fits = (topic, r) => (!shown || (shown === "ready") === (r.state === "ready")) &&
      words.every((w) => `${topic} ${r.name} ${r.does} ${r.say.join(" ")}`.toLowerCase().includes(w));
    const found = topics.map((t) => ({ ...t, rows: t.rows.filter((r) => fits(t.topic, r)) })).filter((t) => t.rows.length);
    $("features-list").replaceChildren(...found.flatMap((t) => [el("h3", {}, t.topic), el("ul", { className: "lines features" }, ...t.rows.map((r) =>
      el("li", {}, el("div", {}, el("strong", {}, r.name), " ", el("span", { className: `state ${r.state}` }, STATES[r.state]),
        el("p", {}, [r.does, r.better].filter(Boolean).join(" ")),
        r.say.length ? el("p", { className: "hint" }, r.say.map((s) => `"${s}"`).join(", ")) : "",
        el("p", {}, r.at ? el("a", { className: "button", href: `/${r.at}`, "aria-label": `Jump to ${r.name}` }, "Jump to it")
          : r.say.length ? el("a", { className: "button", href: `/?try=${encodeURIComponent(r.say[0])}`, "aria-label": `Try ${r.name}` }, "Try it") : ""),
        r.how ? el("p", { className: "hint" }, r.how, " ", r.page ? el("a", { href: "/" + r.page }, "Open") : "") : ""))))]));
    $("features-none").hidden = found.length > 0;
    for (const b of $("features-which").children) b.setAttribute("aria-pressed", String(b.value === shown));
  };

  part("features", async () => {
    const all = await call("/api/features");
    topics = all.topics;
    setText($("features-count"), `${all.ready} of ${all.all} are ready on this computer.`);
    draw();
  });
  $("features-find").oninput = draw;
  for (const b of $("features-which").children) b.onclick = () => { shown = b.value; draw(); };
}
