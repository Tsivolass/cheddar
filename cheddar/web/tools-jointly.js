"use strict";
{
  const act = async (path, data, again) => {
    let answer;
    await attempt(async () => { answer = await call(path, data); });
    if (answer?.words) notice(answer.words);
    again();
    return answer;
  };
  const friendsInto = (select, friends) => {
    const names = friends.map((f) => f.id + f.name).join();
    if (select.dataset.names === names) return;
    select.replaceChildren(...friends.map((f) => el("option", { value: f.id }, f.name)));
    select.dataset.names = names;
  };
  const NOBODY = "First switch on Do things together for a friend, on the Settings page.";

  // -- what I show
  let listed = false;
  const choices = async () => {
    listed = true;
    const answer = await call("/api/screen/choices");
    const chosen = $("show-what").value;
    $("show-what").replaceChildren(...answer.choices.map((c) => el("option", { value: c.key }, c.words)));
    if (answer.choices.some((c) => c.key === chosen)) $("show-what").value = chosen;
  };
  const show = part("show-screen", async () => {
    const { mine, windows, friends } = await call("/api/screen");
    const what = mine && (mine.kind === "screen" ? mine.title : `the window "${mine.title}"`);
    const paused = mine?.state === "minimised" ? " It's minimised, so they see the last picture." : mine?.state === "hidden" ? " Something private is in front, so they see the last picture." : "";
    setText($("show-now"), !mine ? (!windows ? "This only works on a computer with Windows." : friends.length ? "" : NOBODY) : mine.phase === "asked" ? `Asking ${mine.name}` : `${mine.name} sees ${what}.${paused}`);
    $("show-now").hidden = !$("show-now").textContent;
    $("show-stop").hidden = !mine;
    $("show-form").hidden = !!mine || !windows || !friends.length;
    friendsInto($("show-friend"), friends);
    if (!$("show-form").hidden && !listed) await choices();
  }, 2);
  $("show-what").onfocus = () => choices().catch((error) => notice(error.message));
  const start = async (sure) => {
    const data = { friend: $("show-friend").value, what: $("show-what").value, sure };
    const answer = await act("/api/screen/show", data, show);
    if (answer?.private) confirmFirst("This looks private", "Show it anyway?", "Show it", async () => { await call("/api/screen/show", { ...data, sure: true }); show(); });
  };
  $("show-form").onsubmit = (event) => { event.preventDefault(); start(false); };
  $("show-stop").onclick = () => act("/api/screen/stop", {}, show);

  // -- what a friend shows me
  const picture = $("screen-picture");
  let number = 0, looking = false, session = "";
  const watch = async () => {
    if (looking) return;
    looking = true;
    try {
      while (session && !document.hidden && !$("screen").closest(".group").hidden) {
        const response = await fetch(`/screen.jpg?after=${number}`);
        if (!response.ok) break;
        const data = await response.blob();
        const next = Number(await data.slice(0, 8).text());
        if (data.size > 8 && session) {
          const old = picture.src;
          picture.src = URL.createObjectURL(data.slice(8, data.size, "image/jpeg"));
          await picture.decode().catch(() => {});
          if (old) URL.revokeObjectURL(old);
          number = next;
          $("screen-frame").hidden = false;
        } else {
          await new Promise((done) => setTimeout(done, 100));
        }
      }
    } catch {
      // the next look at the page tries again
    }
    looking = false;
  };
  const theirScreen = part("screen", async () => {
    const { theirs } = await call("/api/screen");
    const live = theirs?.phase === "live";
    if ((theirs?.id ?? "") !== session) {
      session = theirs?.id ?? "";
      number = 0;
      $("screen-frame").hidden = true;
      picture.removeAttribute("src");
    }
    setText($("screen-now"), !theirs ? "Nobody is showing you anything." : theirs.phase === "asked" ? `${theirs.name} wants to show you a ${theirs.kind}.` :
      !live ? `Waiting for ${theirs.name}.` : theirs.kind === "screen" ? `${theirs.name}'s screen` : `${theirs.name}'s window "${theirs.title}"`);
    $("screen-ask").hidden = theirs?.phase !== "asked";
    $("screen-buttons").hidden = !theirs || theirs.phase === "asked";
    const over = theirs?.state === "minimised" ? "Minimised" : theirs?.state === "hidden" ? "Hidden for now" : "";
    $("screen-frame").classList.toggle("grey", !!over);
    setText($("screen-over"), over);
    if (live) watch();
  }, 1);
  picture.onclick = async (event) => {
    const box = picture.getBoundingClientRect();
    const x = Math.min(1, Math.max(0, (event.clientX - box.left) / box.width)), y = Math.min(1, Math.max(0, (event.clientY - box.top) / box.height));
    if (!await attempt(() => call("/api/screen/point", { x, y }))) return;
    const dot = $("screen-dot");
    dot.hidden = false;
    // Placed through the DOM, as a style written in the page is not allowed.
    dot.style.left = `${100 * x}%`;
    dot.style.top = `${100 * y}%`;
    clearTimeout(dot.gone);
    dot.gone = setTimeout(() => { dot.hidden = true; }, 3000);
  };
  $("screen-size").onclick = () => {
    const full = $("screen-frame").classList.toggle("full");
    setText($("screen-size"), full ? "Fit to the page" : "Actual size");
  };
  $("screen-yes").onclick = () => act("/api/screen/answer", { yes: true }, theirScreen);
  $("screen-no").onclick = () => act("/api/screen/answer", { yes: false }, theirScreen);
  $("screen-stop").onclick = () => act("/api/screen/stop", {}, theirScreen);

  // -- music
  const music = part("our-music", async () => {
    const { now, connected, friends } = await call("/api/our-music");
    const on = now?.phase === "on";
    setText($("music-now"), !now ? (!connected ? "Connect Spotify on the Control page first. You both need Spotify Premium." : friends.length ? "" : NOBODY) :
      !on ? `Asking ${now.name}` : now.title ? `${now.title}, ${now.playing ? "playing" : "paused"} with ${now.name}.` : `With ${now.name}. Add a song.`);
    $("music-now").hidden = !$("music-now").textContent;
    setText($("music-apart"), on && now.apart !== null ? `${now.apart} seconds apart` : "");
    $("music-next").replaceChildren(...(now?.next ?? []).map((song) => el("li", {}, song)));
    $("music-doing").hidden = !now;
    $("music-play").hidden = $("music-skip").hidden = !on || !now.title;
    $("music-play").dataset.what = now?.playing ? "pause" : "play";
    setText($("music-play"), now?.playing ? "Pause" : "Play");
    $("music-add").hidden = !on;
    $("music-ask").hidden = !!now || !connected || !friends.length;
    friendsInto($("music-friend"), friends);
  }, 2);
  $("music-ask").onsubmit = async (event) => {
    event.preventDefault();
    await act("/api/our-music/ask", { friend: $("music-friend").value, song: $("music-first").value }, music);
  };
  $("music-add").onsubmit = async (event) => {
    event.preventDefault();
    if (await act("/api/our-music/add", { song: $("music-song").value }, music)) $("music-song").value = "";
  };
  $("music-play").onclick = () => act("/api/our-music/do", { what: $("music-play").dataset.what }, music);
  $("music-skip").onclick = () => act("/api/our-music/do", { what: "skip" }, music);
  $("music-stop").onclick = () => act("/api/our-music/do", { what: "stop" }, music);
}
