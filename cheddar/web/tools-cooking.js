"use strict";
{
  const does = (again, path, data) => async () => { await attempt(() => call(path, data)); again(); };
  const line = () => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), el("div", { className: "row tight" }));
  const words = (node, title, hint) => { setText(node.querySelector("strong"), title); setText(node.querySelector(".hint"), hint); };
  const own = (input, value) => { if (document.activeElement !== input) input.value = value; };

  // ---- cooking ----------------------------------------------------------------------------------

  let lock = null, asking = false;
  /** The screen stays on while something is being cooked and can be seen. */
  async function awake(wanted) {
    wanted &&= !document.hidden && !$("cooking").closest(".group").hidden;
    if (!wanted) {
      lock?.release();
      lock = null;
    } else if (!asking && (!lock || lock.released) && navigator.wakeLock) {
      asking = true;
      try { lock = await navigator.wakeLock.request("screen"); } catch { lock = null; }      // not allowed now, such as on low battery
      asking = false;
    }
  }
  addEventListener("hashchange", () => setTimeout(() => { if ($("cooking").closest(".group").hidden) awake(false); }));

  let cooked = false;
  const cooking = part("cooking", async () => {
    const got = await call("/api/cooking"), now = got.session;
    cooked = Boolean(now);
    awake(cooked);
    $("cooking-now").hidden = !now;
    if (now) {
      setText($("cooking-name"), now.name + (now.at >= 0 ? `: step ${now.at + 1} of ${now.steps}` : ""));
      setText($("cooking-step"), now.at >= 0 ? now.step : "Press next to start.");
      $("cooking-back").disabled = now.at <= 0;
      setText($("cooking-next"), now.at + 1 >= now.steps ? "Done" : "Next");
      $("cooking-time").hidden = !now.time;
      if (now.time) setText($("cooking-time"), `Time ${now.time}`);
      own($("cooking-people"), now.people || "");
      $("cooking-people").disabled = !now.serves;
      $("cooking-metric").checked = now.metric;
      keyed($("cooking-ingredients"), now.ingredients.map((i, n) => ({ ...i, n })), (i) => i.n, (i) => {
        const tick = el("input", { type: "checkbox", onchange: () => does(cooking, "/api/cooking/tick", { n: i.n, on: tick.checked })() });
        return el("li", {}, el("label", { className: "switch" }, tick, el("span")));
      }, (node, i) => {
        setText(node.querySelector("span"), i.words);
        node.querySelector("input").checked = i.ticked;
      });
    }
    keyed($("cooking-timers"), got.timers, (t) => t.id, () => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" }))),
      (node, t) => words(node, sentence(t.name || "timer"), `${t.left} left`));
    keyed($("cooking-recipes"), got.recipes, (r) => r.id, (r) => {
      const node = line();
      node.lastChild.append(button("Cook", does(cooking, "/api/cooking/begin", { id: r.id })),
        button("Delete", () => confirmFirst("Delete this recipe?", r.name, "Delete", () => call("/api/cooking/remove", { id: r.id })).then(cooking)));
      return node;
    }, (node, r) => words(node, r.name, [`${r.steps} steps`, r.serves && `for ${r.serves}`].filter(Boolean).join(", ")));
    $("cooking-none").hidden = got.recipes.length > 0;
    $("cooking-photo-row").hidden = !got.claude;
  }, 3);
  document.addEventListener("visibilitychange", () => awake(cooked));

  for (const way of ["next", "back", "stop"]) $("cooking-" + way).onclick = does(cooking, "/api/cooking/step", { way });
  $("cooking-time").onclick = does(cooking, "/api/cooking/timer", {});
  $("cooking-people").onchange = () => does(cooking, "/api/cooking/people", { people: Number($("cooking-people").value) })();
  $("cooking-metric").onchange = () => does(cooking, "/api/cooking/metric", { on: $("cooking-metric").checked })();
  for (const [form, field, key] of [["cooking-link", "cooking-url", "link"], ["cooking-paste", "cooking-words", "words"]]) {
    $(form).onsubmit = async (event) => {
      event.preventDefault();
      const send = $(form).querySelector("button");
      send.disabled = true;
      if (await attempt(() => call("/api/cooking/add", { [key]: $(field).value }))) $(form).reset();
      send.disabled = false;
      cooking();
    };
  }
  $("cooking-photo").onchange = async () => {
    const file = $("cooking-photo").files[0];
    if (!file) return;
    notice("Reading it.");
    await attempt(async () => call("/api/cooking/add", { photo: await photoFrom(file, 2400) }));
    $("cooking-photo").value = "";
    cooking();
  };

  // ---- chores -----------------------------------------------------------------------------------

  const chores = part("chores", async () => {
    const got = await call("/api/chores");
    keyed($("chores-list"), got.rows, (r) => r.id, (r) => {
      const node = line(), who = el("input", { maxLength: 40, placeholder: "Who did it", "aria-label": `Who did ${r.name}`, size: 10 });
      node.lastChild.append(who, button("Did it", async () => {
        const name = who.value.trim() || who.dataset.turn;
        if (!name) return notice("Write who did it.");
        if (await attempt(() => call("/api/chores/done", { id: r.id, who: name }))) who.value = "";
        chores();
      }), button("Delete", () => confirmFirst("Delete this chore?", r.name, "Delete", () => call("/api/chores/remove", { id: r.id })).then(chores)));
      return node;
    }, (node, r) => {
      const who = node.querySelector("input");
      who.dataset.turn = r.turn || "";
      who.placeholder = r.turn || "Who did it";
      words(node, sentence(r.name), [r.turn && `${r.turn}'s turn`, r.every && (r.every === 1 ? "every day" : `every ${r.every} days`), r.weight > 1 && `weight ${r.weight}`,
        r.people.join(", "), r.last && `last: ${r.last}`].filter(Boolean).join(" · "));
    });
    const away = got.away.map((a) => `${a.name} is away until ${a.until}`);
    setText($("chores-points"), [got.points.length ? "Last four weeks: " + got.points.map(([n, p]) => `${n} ${p}`).join(", ") : "", ...away].filter(Boolean).join(". "));
    $("chores-reminder").checked = got.reminder;
  }, 15);
  $("chores-form").onsubmit = async (event) => {
    event.preventDefault();
    const data = { name: $("chores-name").value, people: $("chores-people").value, every: Number($("chores-every").value), weight: Number($("chores-weight").value) };
    if (await attempt(() => call("/api/chores/add", data))) $("chores-form").reset();
    chores();
  };
  $("chores-reminder").onchange = () => does(chores, "/api/chores/reminder", { on: $("chores-reminder").checked })();
  $("chores-undo").onclick = does(chores, "/api/chores/undo", {});

  // ---- sleep ------------------------------------------------------------------------------------

  const SVG = "http://www.w3.org/2000/svg";
  const shape = (tag, props, text) => {
    const node = document.createElementNS(SVG, tag);
    for (const [key, value] of Object.entries(props)) node.setAttribute(key, value);
    if (text) node.textContent = text;
    return node;
  };
  /** A bar for each night, from bed to up. The minutes are counted from 6 in the evening. */
  function chart(nights) {
    const left = 46, width = 264, x = (minutes) => left + (Math.min(minutes, 20 * 60) / (20 * 60)) * width, height = nights.length * 16 + 16;
    const svg = shape("svg", { viewBox: `0 0 ${left + width + 10} ${height}`, width: "100%", role: "img", "aria-label": "When you slept, night by night", fill: "currentColor", "font-size": "10" });
    for (const [minutes, label] of [[4 * 60, "22"], [8 * 60, "02"], [12 * 60, "06"], [16 * 60, "10"]]) {
      svg.append(shape("line", { x1: x(minutes), x2: x(minutes), y1: 0, y2: height - 14, stroke: "currentColor", "stroke-opacity": "0.25" }),
        shape("text", { x: x(minutes), y: height - 3, "text-anchor": "middle" }, label));
    }
    nights.forEach((n, i) => {
      const bar = shape("rect", { x: x(n.bed), y: i * 16 + 3, width: Math.max(2, x(n.up) - x(n.bed)), height: 10, rx: 3, "fill-opacity": "0.7" });
      bar.append(shape("title", {}, `${n.name}: ${n.said}`));
      svg.append(shape("text", { x: 0, y: i * 16 + 11 }, n.name), bar);
    });
    return svg;
  }

  let drawn = "";
  const sleeping = part("sleeplog", async () => {
    const got = await call("/api/sleep");
    $("sleeplog-on").checked = got.on;
    $("sleeplog-camera").checked = got.camera;
    $("sleeplog-camera-row").hidden = !got.on || !got.has_camera;
    setText($("sleeplog-last"), got.last);
    setText($("sleeplog-average"), got.average);
    setText($("sleeplog-went"), got.went);
    const now = JSON.stringify(got.nights);
    if (now !== drawn) {
      drawn = now;
      $("sleeplog-chart").replaceChildren(...(got.nights.length ? [chart(got.nights)] : []));
      $("sleeplog-nights").replaceChildren(...got.nights.slice(0, 5).map((n) => el("li", {}, el("div", {}, el("strong", {}, n.name), el("span", { className: "hint" }, n.said)))));
    }
    $("sleeplog-forget").hidden = !got.nights.length;
  }, 60);
  $("sleeplog-on").onchange = () => does(sleeping, "/api/sleep", { on: $("sleeplog-on").checked })();
  $("sleeplog-camera").onchange = () => does(sleeping, "/api/sleep", { camera: $("sleeplog-camera").checked })();
  $("sleeplog-forget").onclick = () => confirmFirst("Delete every night?", "This can't be undone.", "Delete", () => call("/api/sleep/forget", {})).then(sleeping);

  // ---- spare parts ------------------------------------------------------------------------------

  const spares = part("spares", async () => {
    const got = await call("/api/spares");
    keyed($("spares-list"), got.rows, (r) => r.id, (r) => {
      const node = line(), months = el("input", { type: "number", min: 0, max: 120, inputMode: "numeric", "aria-label": `Change the ${r.part} of the ${r.thing} every how many months`, size: 4 });
      months.onchange = () => does(spares, "/api/spares/every", { id: r.id, months: Number(months.value) })();
      node.lastChild.append(el("label", {}, "Every ", months, " months"), button("Changed today", does(spares, "/api/spares/changed", { id: r.id })),
        button("Buy", does(spares, "/api/spares/buy", { id: r.id })),
        button("Delete", () => confirmFirst("Delete this part?", `${r.thing}: ${r.part}`, "Delete", () => call("/api/spares/remove", { id: r.id })).then(spares)));
      return node;
    }, (node, r) => {
      words(node, `${sentence(r.thing)}: ${r.part}`, [r.due && "Time to change it", r.changed && `Changed: ${r.changed}`, r.spare].filter(Boolean).join(" · "));
      own(node.querySelector("input"), r.months || "");
    });
    $("spares-label-row").hidden = !got.claude;
  }, 20);
  $("spares-form").onsubmit = async (event) => {
    event.preventDefault();
    if (await attempt(() => call("/api/spares/add", { thing: $("spares-thing").value, part: $("spares-part").value }))) $("spares-form").reset();
    spares();
  };
  $("spares-label").onchange = async () => {
    const file = $("spares-label").files[0];
    if (!file) return;
    notice("Reading it.");
    const thing = $("spares-thing").value.trim();
    await attempt(async () => {
      const got = await call("/api/spares/label", { photo: await photoFrom(file, 2400), thing });
      if (!thing) $("spares-part").value = got.part;
      else $("spares-form").reset();
      return got;
    });
    $("spares-label").value = "";
    spares();
  };
}
