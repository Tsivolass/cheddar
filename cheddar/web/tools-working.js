"use strict";
{
  const change = async (path, data) => { const done = await attempt(() => call(path, data)); again(); return done; };
  const row = (...buttons) => el("li", {}, el("div", {}, el("strong"), el("span", { className: "hint" })), ...buttons);
  const copy = async (text) => {
    try {
      await navigator.clipboard.writeText(text);
      notice("Copied.");
    } catch {
      notice("Select the text and copy it yourself.");
    }
  };
  let shown = 0;
  // Where app passwords are made. Set here, since my pages name no other sites in their markup.
  $("mail-gmail").href = "https://myaccount.google.com/apppasswords";
  $("mail-icloud").href = "https://account.apple.com";
  $("mail-yahoo").href = "https://login.yahoo.com/account/security";

  const again = part("meeting", async () => {
    const { meeting, check, mail } = await call("/api/working");
    setText($("meeting-switch"), meeting.on ? "The meeting is over" : "Start");
    $("meeting-switch").onclick = () => change("/api/meeting", { on: !meeting.on });
    setText($("meeting-state"), meeting.on ? "Meeting mode is on." : "");
    keyed($("meeting-list"), meeting.private, (p) => p, (p) => row(button("Remove", () => change("/api/meeting/private", { name: p, remove: true }), { "aria-label": `Don't hide ${p}` })),
      (node, p) => setText(node.querySelector("strong"), p));
    keyed($("meeting-suggested"), meeting.suggested, (p) => p, (p) => button(`Add ${p}`, () => change("/api/meeting/private", { name: p })));
    if (document.activeElement !== $("meeting-notes")) $("meeting-notes").value = meeting.notes;
    $("meeting-auto").checked = meeting.byItself;
    $("meeting-written").checked = meeting.writesOnly;

    $("proofread-found").hidden = !check;
    if (check) {
      const problems = check.problems.concat(check.trouble ? [check.trouble] : []);
      keyed($("proofread-problems"), problems.length ? problems : ["I found nothing."], (p) => p, (p) => el("li", {}, el("div", {}, p)));
      $("proofread-new").hidden = !check.corrected;
      setText($("proofread-corrected"), check.corrected);
    }

    $("mail-form").hidden = Boolean(mail.address);
    $("mail-there").hidden = !mail.address;
    setText($("mail-who"), mail.address);
    const found = mail.found;
    setText($("mail-said"), !found ? "" : found.trouble || (found.rows.length ? (found.claude ? "" : "My guess, without Claude.") : "I see nothing that needs you."));
    keyed($("mail-list"), found ? found.rows : [], (r) => r.id, () => el("li", {},
      el("div", {}, el("strong"), el("span", { className: "hint" }), el("pre")),
      button("Copy", (event) => copy(event.target.closest("li").item.draft)),
      el("a", { className: "visit" }, "Reply in your mail program")), (node, r) => {
      setText(node.querySelector("strong"), `${r.name} ${r.what}${r.until ? `, by ${r.until}` : ""}`);
      setText(node.querySelector(".hint"), r.subject);
      setText(node.querySelector("pre"), r.draft);
      node.querySelector("pre").hidden = node.querySelector("button").hidden = !r.draft;
      const link = node.querySelector("a");
      link.hidden = !r.link || !r.draft;
      if (!link.hidden) link.href = r.link;
      node.classList.toggle("good", r.id === mail.chosen);
    });
    if (mail.chosen && mail.chosen !== shown) $("mail-list").querySelector(".good")?.scrollIntoView({ block: "nearest" });
    shown = mail.chosen;
    for (const id of ["meeting", "proofread", "inbox", "password"]) $(id).hidden = false;
    $("password-insecure").hidden = window.isSecureContext;
    $("password-go").disabled = !window.isSecureContext;
  }, 10);

  $("meeting-add").onsubmit = async (event) => {
    event.preventDefault();
    if (await change("/api/meeting/private", { name: $("meeting-name").value })) $("meeting-add").reset();
  };
  $("meeting-notes-form").onsubmit = async (event) => {
    event.preventDefault();
    $("meeting-notes").blur();
    if (await change("/api/meeting/choose", { notes: $("meeting-notes").value })) notice("Saved.");
  };
  $("meeting-auto").onchange = () => change("/api/meeting/choose", { byItself: $("meeting-auto").checked });
  $("meeting-written").onchange = () => change("/api/meeting/choose", { writesOnly: $("meeting-written").checked });

  const busy = async (which, path, data) => {
    $(which).disabled = true;
    const done = await change(path, data);
    $(which).disabled = false;
    return done;
  };
  $("proofread-form").onsubmit = (event) => {
    event.preventDefault();
    busy("proofread-go", "/api/proofread", { text: $("proofread-text").value });
  };
  $("proofread-copy").onclick = () => copy($("proofread-corrected").textContent);
  $("mail-form").onsubmit = async (event) => {
    event.preventDefault();
    const data = { address: $("mail-address").value, password: $("mail-password").value, host: $("mail-host").value };
    if (await busy("mail-save", "/api/mail/connect", data)) $("mail-form").reset();
  };
  $("mail-look").onclick = () => busy("mail-look", "/api/mail/look", {});
  $("mail-off").onclick = async () => {
    if (await confirmFirst("Disconnect your mail?", "I forget the app password.", "Disconnect", () => call("/api/mail/disconnect", {}))) again();
  };

  // The password is turned into its fingerprint here. Only the first five letters of that leave the browser.
  $("password-form").onsubmit = async (event) => {
    event.preventDefault();
    const password = $("password-words").value;
    $("password-words").value = "";
    if (!password || !window.isSecureContext) return;
    setText($("password-answer"), "Looking");
    try {
      const bytes = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(password));
      const hash = [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();
      const { range } = await call("/api/password", { prefix: hash.slice(0, 5) });
      const found = range.split("\n").map((line) => line.trim().split(":")).find(([rest]) => rest === hash.slice(5));
      const times = found ? Number(found[1]) : 0;
      setText($("password-answer"), times
        ? `Yes. It turned up ${count(times, "time")} in leaks. Stop using it: change it everywhere you used it, to a long one that you use nowhere else.`
        : "I don't find it in any known leak. That doesn't make it a strong one.");
    } catch (error) {
      setText($("password-answer"), "");
      notice(error.message);
    }
  };
}
