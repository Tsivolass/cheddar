"use strict";
{
  const change = async (path, data, again) => { const worked = await attempt(() => call(path, data)); await again(); return worked; };

  // ---- ask my life

  part("my-life", async () => {});
  $("life-form").onsubmit = async (event) => {
    event.preventDefault();
    let found;
    if (!await attempt(async () => { found = await call("/api/life", { words: $("life-words").value }); })) return;
    $("life-found").hidden = false;
    setText($("life-say"), found.say);
    $("life-lines").replaceChildren(...found.lines.map((line) => el("li", {}, el("div", {}, el("strong", {}, line.what), el("span", { className: "hint" }, [line.when, line.from].filter(Boolean).join(". "))),
      line.picture ? el("a", { href: picturePath(line.picture), target: "_blank" }, "Open") : line.page ? el("a", { href: line.page }, "Open") : null)));
  };

  // ---- decide with me

  const step = (said, wanted) => {
    $("decide-now").hidden = !said;
    setText($("decide-say"), said);
    $("decide-answer").hidden = !wanted;
    $("decide-after").hidden = wanted;
  };
  const deciding = part("decide", async () => {
    const s = await call("/api/decide");
    step(s.question || s.done, !!s.question);
    $("decide-knows").checked = s.knows;
    keyed($("decide-waiting"), s.waiting, (w) => w.id, (w) => {
      const words = el("input", { maxLength: 300, required: true, autocomplete: "off", "aria-label": "How did it go?" });
      const form = el("form", { className: "row" }, el("span", {}, w.question), words, el("button", { type: "submit" }, "Save"));
      form.onsubmit = (event) => { event.preventDefault(); change("/api/decide/went", { id: w.id, words: words.value }, deciding); };
      return form;
    });
    $("decide-old").hidden = !s.kept.length;
    keyed($("decide-kept"), s.kept, (r) => r.id, (r) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })),
      el("div", { className: "row" }, button("Delete", () => change("/api/decide/remove", { id: r.id }, deciding), { className: "danger" }))), (node, r) => {
      setText(node.querySelector("strong"), sentence(r.pick || r.choice));
      setText(node.querySelector(".hint"), [r.because && `Because ${r.because}.`, r.outcome && `How it went: ${r.outcome}`, r.ask && `I'll ask on ${r.ask}.`].filter(Boolean).join(" "));
    });
  });
  const send = async (path, data) => {
    let found;
    if (!await attempt(async () => { found = await call(path, data); })) return;
    $("decide-words").value = "";
    step(found.say, found.wanted);
    if (found.wanted) $("decide-words").focus();
  };
  $("decide-form").onsubmit = (event) => { event.preventDefault(); send("/api/decide/start", { choice: $("decide-choice").value }); };
  $("decide-answer").onsubmit = (event) => { event.preventDefault(); send("/api/decide/answer", { words: $("decide-words").value }); };
  $("decide-stop").onclick = () => change("/api/decide/stop", {}, deciding);
  $("decide-keep").onclick = () => change("/api/decide/keep", {}, deciding);
  $("decide-remind").onclick = () => change("/api/decide/keep", { days: 30 }, deciding);
  $("decide-knows").onchange = () => change("/api/decide/knows", { on: $("decide-knows").checked }, deciding);

  // ---- trips

  /** A phone keeps the copy for when it has no connection. Only where the browser allows that: on this computer, or over https. */
  const keepCopy = async (any) => {
    if (!("serviceWorker" in navigator) || !window.caches) return;
    try {
      const cache = await caches.open("trip");
      if (!any) return await cache.delete("/trip.html");
      await navigator.serviceWorker.register("/sw.js");
      await cache.addAll(["/trip.html", "/style.css"]);
    } catch { /* the page works without it */ }
  };
  const item = (trip, it) => el("li", {}, el("div", {}, el("strong", {}, `${it.time} ${it.what}`.trim()), it.code ? el("p", { className: "big-answer" }, it.code) : null,
    it.seat ? el("span", { className: "hint" }, `Seat ${it.seat}`) : null, it.address ? el("span", { className: "hint" }, it.address) : null),
    it.id ? el("div", { className: "row" }, button("Delete", () => confirmFirst("Delete this booking?", it.what, "Delete", () => change("/api/trips/remove", { id: trip.id, booking: it.id }, travel)), { className: "danger" })) : null);
  const card = (trip) => {
    const checkin = el("input", { type: "checkbox", checked: trip.checkin, onchange: (e) => change("/api/trips/checkin", { id: trip.id, on: e.target.checked }, travel) });
    return el("div", { className: "outcome" }, el("h3", {}, trip.place), el("p", { className: "hint" }, trip.when),
      trip.leave ? el("p", { className: "note" }, trip.leave) : null,
      trip.missing.length ? el("p", { className: "hint" }, `Missing: ${trip.missing.join(", ")}.`) : null,
      ...trip.days.map((day) => el("div", {}, el("h4", {}, day.day), el("ul", { className: "lines" }, ...day.items.map((it) => item(trip, it))))),
      trip.flight ? el("label", { className: "switch" }, checkin, el("span", {}, "Tell me a day before the flight to check in")) : null,
      el("div", { className: "row" }, button("Delete the trip", () => confirmFirst("Delete this trip?", trip.place, "Delete", () => change("/api/trips/remove", { id: trip.id }, travel)), { className: "danger" })));
  };
  const travel = part("trips", async () => {
    const s = await call("/api/trips");
    keyed($("trip-list"), s.trips, (t) => JSON.stringify(t), card);
    $("trip-none").hidden = !!s.trips.length;
    $("trip-copy").hidden = !s.trips.length;
    $("trip-read").hidden = !s.claude;
    setText($("trip-ways"), Object.entries(s.travel).map(([place, minutes]) => `${sentence(place)}: ${minutes} minutes.`).join(" "));
    if (!$("trip-buffers").contains(document.activeElement)) {
      $("trip-buffers").replaceChildren(...Object.entries(s.buffers).map(([kind, minutes]) => el("label", {}, `${sentence(kind)}, minutes `,
        el("input", { type: "number", min: 0, max: 600, value: minutes, onchange: (e) => change("/api/trips/buffer", { kind, minutes: Number(e.target.value) }, travel) }))));
    }
    keepCopy(s.trips.length);
  });

  const reading = async (data) => {
    notice("Reading it. This takes a moment.");
    return change("/api/trips/read", data, travel);
  };
  const chosen = (input, send_) => async () => {
    const file = $(input).files[0];
    $(input).value = "";
    if (file) await send_(file);
  };
  $("trip-photo-go").onclick = () => $("trip-photo").click();
  $("trip-photo").onchange = chosen("trip-photo", async (file) => {
    let photo;
    if (await attempt(async () => { photo = await photoFrom(file, 2000); })) await reading({ photo });
  });
  $("trip-file-go").onclick = () => $("trip-file").click();
  $("trip-file").onchange = chosen("trip-file", async (file) => {
    if (file.size > 12e6) return notice("That file is too big.");
    const address = await new Promise((done) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.readAsDataURL(file);
    });
    await reading({ file: address.split(",")[1] });
  });
  $("trip-paste").onsubmit = async (event) => {
    event.preventDefault();
    if (await reading({ words: $("trip-words").value })) $("trip-paste").reset();
  };
  $("trip-form").onsubmit = async (event) => {
    event.preventDefault();
    const fields = Object.fromEntries(["kind", "from", "to", "start", "end", "code", "seat", "name", "address"].map((k) => [k, $(`trip-${k}`).value]));
    if (await change("/api/trips/add", fields, travel)) $("trip-form").reset();
  };
  $("trip-way").onsubmit = async (event) => {
    event.preventDefault();
    if (await change("/api/trips/travel", { place: $("trip-place").value, minutes: Number($("trip-minutes").value) }, travel)) $("trip-way").reset();
  };
}
