"use strict";
// Each part of this page is a script of its own, inside braces so that their names don't meet. They all start with `part(...)`.
// The sections are in groups, one of which is shown. A part asks for nothing while its group is hidden.

const parts = [];
/** `load()` gets what the part needs and shows it. It runs when its group is opened, after `again()`, and every `seconds` while it is in view. */
function part(id, load, seconds = 0) {
  let wait = null;
  const group = $(id).closest(".group");
  const again = async () => {
    clearTimeout(wait);
    try {
      await load();
      $(id).hidden = false;
    } catch (error) {
      if (!$(id).hidden) notice(error.message);
    }
    if (seconds) wait = setTimeout(() => (document.hidden || group.hidden ? null : again()), seconds * 1000);
  };
  parts.push({ group, again, seconds });
  return again;
}

/** Shows the group that has this address: "#games", or "#parcels" for a section in one. */
async function openGroup(address, scroll) {
  const groups = [...document.querySelectorAll(".group")];
  const wanted = document.getElementById(address.slice(1));
  const group = wanted?.closest(".group") ?? groups.find((g) => g.id === localStorage.getItem("tools")) ?? groups[0];
  localStorage.setItem("tools", group.id);
  $("groups").replaceChildren(...groups.map((g) => el("a", { href: `#${g.id}`, ariaCurrent: g === group ? "page" : null }, g.dataset.name)));
  for (const g of groups) g.hidden = g !== group;
  await Promise.allSettled(parts.filter((p) => p.group === group).map((p) => p.again()));
  if (scroll && wanted && wanted !== group) wanted.scrollIntoView();
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) for (const p of parts) if (p.seconds && !p.group.hidden) p.again(); });
addEventListener("hashchange", () => openGroup(location.hash, true));
addEventListener("load", async () => {
  const all = openGroup(location.hash, false);
  await Promise.race([all, new Promise((done) => setTimeout(done, 1000))]);      // one that takes long doesn't hold up the others
  $("tools").hidden = false;
  await all;
  $("loading").hidden = true;
  if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
});
