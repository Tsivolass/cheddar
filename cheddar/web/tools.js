"use strict";
// Each part of this page is a script of its own, inside braces so that their names don't meet. They all start with `part(...)`.

const parts = [];
/** `load()` gets what the part needs and shows it. It runs now, after `again()`, and every `seconds` while the page is in view. */
function part(id, load, seconds = 0) {
  let wait = null;
  const again = async () => {
    clearTimeout(wait);
    try {
      await load();
      $(id).hidden = false;
    } catch (error) {
      if (!$(id).hidden) notice(error.message);
    }
    if (seconds) wait = setTimeout(() => (document.hidden ? null : again()), seconds * 1000);
  };
  parts.push(again());
  if (seconds) document.addEventListener("visibilitychange", () => { if (!document.hidden) again(); });
  return again;
}
addEventListener("load", async () => {
  await Promise.allSettled(parts);
  $("loading").hidden = true;
  $("tools").hidden = false;
  if (location.hash) document.querySelector(location.hash)?.scrollIntoView();
});
