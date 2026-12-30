"use strict";
{
  const WORDS = { none: "It isn't set up yet.", open: "It's ready.", locked: "It's ready, and the computer is locked now.", elsewhere: "It's ready, but somebody else is signed in just now.",
    again: "Windows didn't take the password twice, so I stopped trying. Type it in anew." };
  const again = part("unlocking", async () => {
    const { windows, state, voice } = await call("/api/unlock");
    setText($("unlock-state"), windows ? WORDS[state] ?? "" : "This only works on Windows.");
    $("unlock-now").hidden = state !== "locked";
    $("unlock-setup").hidden = !windows;
    setText($("unlock-setup"), state === "none" ? "Set it up" : "Change the password");
    $("unlock-away").hidden = $("unlock-voice-row").hidden = state === "none";
    $("unlock-voice").checked = voice;
  }, 5);
  $("unlock-now").onclick = () => attempt(async () => notice((await call("/api/unlock", {})).text)).then(again);
  const window_ = (data) => attempt(async () => { await call("/api/unlock/setup", data); notice("Look at the screen of this computer: Windows asks there."); });
  $("unlock-setup").onclick = () => window_({});
  $("unlock-away").onclick = async () => { if (await confirmFirst("Forget the password?", "Then I can't unlock this computer any more.", "Forget it", () => call("/api/unlock/setup", { away: true }))) again(); };
  $("unlock-voice").onchange = () => attempt(() => call("/api/unlock/voice", { on: $("unlock-voice").checked })).then(again);
}
