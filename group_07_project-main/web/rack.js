// The rack is a visual selector for the single connected console.
// Other slots are scenery until a real target is configured for them.
function rackAlertEntries(fleet) {
  return (Array.isArray(fleet?.servers) ? fleet.servers : [])
    .filter((server) => server && (server.state === "attention" || server.state === "unreachable"))
    .map((server) => {
      const tone = server.state === "unreachable" ||
        (Array.isArray(server.attention) ? server.attention : []).some((item) =>
          /critical|fault|non-recoverable/i.test(item)) ? "fault" : "warn";
      return { name: String(server.name || "Unknown server"), tone,
        label: server.state === "unreachable" ? "Unreachable" : tone === "fault" ? "Error" : "Warning" };
    });
}

document.addEventListener("DOMContentLoaded", () => {
  const rack = document.getElementById("rack-view");
  const consoleView = document.getElementById("console-view");
  const server = document.getElementById("rack-server");
  const open = document.getElementById("rack-open");
  const back = document.getElementById("rack-back");
  const hint = document.getElementById("rack-hint");
  const rackName = document.querySelector("#rack-detail h2");
  const serverName = document.querySelector("#rack-server strong");
  const scene = document.querySelector(".rack-scene");
  const select = document.getElementById("rack-select");
  const mode3d = document.getElementById("rack-mode-3d");
  const mode2d = document.getElementById("rack-mode-2d");
  const flatServer = document.getElementById("rack-2d-server");
  if (!rack || !consoleView || !server || !open || !back) return;
  let alertSignature = null;
  function setMode(mode) {
    const twoD = mode === "2d";
    scene.classList.toggle("two-d", twoD);
    rack.classList.toggle("two-d", twoD);
    document.querySelector(".rack-2d-menu").hidden = !twoD;
    mode3d.setAttribute("aria-pressed", String(!twoD));
    mode2d.setAttribute("aria-pressed", String(twoD));
    localStorage.setItem("rack-view-mode", mode);
    scene.dispatchEvent(new CustomEvent("rack:mode", { detail: { mode } }));
  }
  mode3d.addEventListener("click", () => setMode("3d"));
  mode2d.addEventListener("click", () => setMode("2d"));
  setMode(localStorage.getItem("rack-view-mode") === "2d" ? "2d" : "3d");

  function show(view) {
    const inConsole = view === "console";
    rack.hidden = inConsole;
    consoleView.hidden = !inConsole;
    back.hidden = !inConsole;
    document.body.classList.toggle("rack-mode", !inConsole);
    document.dispatchEvent(new CustomEvent("rack:view", { detail: { view } }));
    if (inConsole) document.getElementById("capture-area")?.focus?.();
  }

  function selectServer() {
    server.setAttribute("aria-pressed", "true");
    flatServer.setAttribute("aria-pressed", "true");
    open.disabled = false;
    hint.textContent = `${rackName.textContent} selected. Open its live status and remote console.`;
    scene.dispatchEvent(new CustomEvent("rack:selected"));
  }
  server.addEventListener("click", selectServer);
  select.addEventListener("click", selectServer);
  flatServer.addEventListener("click", () => { selectServer(); location.hash = "console"; show("console"); });
  scene.addEventListener("rack:select", selectServer);
  open.addEventListener("click", () => { location.hash = "console"; show("console"); });
  back.addEventListener("click", () => { location.hash = "rack"; show("rack"); server.focus(); });
  window.addEventListener("hashchange", () => show(location.hash === "#console" ? "console" : "rack"));
  show(location.hash === "#console" ? "console" : "rack");

  document.addEventListener("console:status", (event) => {
    const state = event.detail || {};
    const onlyServer = Array.isArray(state.fleet?.servers) && state.fleet.servers.length === 1
      ? state.fleet.servers[0] : null;
    if (onlyServer?.name) {
      rackName.textContent = onlyServer.name;
      serverName.textContent = onlyServer.name;
      document.getElementById("rack-2d-name").textContent = onlyServer.name;
      server.setAttribute("aria-label", `Select ${onlyServer.name}, slot U03`);
      if (server.getAttribute("aria-pressed") === "true")
        hint.textContent = `${onlyServer.name} selected. Open its live status and remote console.`;
    }
    const power = typeof consolePower === "function" ? consolePower(state) : null;
    const bmc = typeof consoleFleetBmc === "function" ? consoleFleetBmc(state) : null;
    document.getElementById("rack-power").textContent = `Power ${power?.state || "unknown"}`;
    document.getElementById("rack-bmc").textContent = bmc?.state === "unreachable" ? "BMC unreachable"
      : bmc?.state === "attention" ? "BMC attention" : bmc ? "BMC online" : "BMC unconfigured";

    const entries = rackAlertEntries(state.fleet);
    const signature = JSON.stringify({ loaded: !!state.fleet, entries });
    if (signature === alertSignature) return;
    alertSignature = signature;
    const list = document.getElementById("rack-alerts-list");
    const empty = document.getElementById("rack-alerts-empty");
    list.replaceChildren();
    empty.hidden = entries.length > 0;
    empty.textContent = state.fleet ? "No servers need attention." : "Fleet status unavailable.";
    for (const entry of entries) {
      const item = document.createElement("li");
      item.dataset.tone = entry.tone;
      const link = document.createElement("a");
      link.href = `/servers.html#server-${encodeURIComponent(entry.name)}`;
      const name = document.createElement("span");
      name.textContent = entry.name;
      const label = document.createElement("small");
      label.textContent = entry.label + " ↗";
      link.append(name, label);
      item.append(link);
      list.append(item);
    }
  });
});
