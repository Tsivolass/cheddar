"use strict";
{
  let state = null;
  const again = part("offline", async () => {
    state = await call("/api/own");
    const { supported, installed, progress, trouble, size, running } = state;
    const loading = progress !== null;
    setText($("own-state"), !supported ? "It only runs on Windows and Linux so far." : loading ? `Downloading: ${progress}% of ${size}` : installed ? (running ? "It's running." : "It's here, and resting.") : trouble || `The download is ${size}.`);
    $("own-get").hidden = !supported || installed || loading;
    $("own-cancel").hidden = !loading;
    $("own-remove").hidden = !installed;
    $("own-when-row").hidden = !installed;
    if (document.activeElement !== $("own-when")) $("own-when").value = state.when;
  }, 5);
  const change = async (data) => { await attempt(() => call("/api/own", data)); again(); };
  $("own-get").onclick = () => change({ do: "install" });
  $("own-cancel").onclick = () => change({ do: "cancel" });
  $("own-remove").onclick = async () => { if (await confirmFirst("Delete the offline brain?", `That frees ${state.size}. You can download it again.`, "Delete", () => call("/api/own", { do: "remove" }))) again(); };
  $("own-when").onchange = () => change({ when: $("own-when").value });
}
