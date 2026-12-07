// The rack is a visual selector for the single connected console.
// Other slots are scenery until a real target is configured for them.
document.addEventListener("DOMContentLoaded", () => {
  const rack = document.getElementById("rack-view");
  const consoleView = document.getElementById("console-view");
  const server = document.getElementById("rack-server");
  const open = document.getElementById("rack-open");
  const back = document.getElementById("rack-back");
  const hint = document.getElementById("rack-hint");
  if (!rack || !consoleView || !server || !open || !back) return;

  function show(view) {
    const inConsole = view === "console";
    rack.hidden = inConsole;
    consoleView.hidden = !inConsole;
    back.hidden = !inConsole;
    document.body.classList.toggle("rack-mode", !inConsole);
    if (inConsole) document.getElementById("capture-area")?.focus?.();
  }

  server.addEventListener("click", () => {
    server.setAttribute("aria-pressed", "true");
    open.disabled = false;
    hint.textContent = "Server 01 selected. Open its live status and remote console.";
  });
  open.addEventListener("click", () => { location.hash = "console"; show("console"); });
  back.addEventListener("click", () => { location.hash = "rack"; show("rack"); server.focus(); });
  window.addEventListener("hashchange", () => show(location.hash === "#console" ? "console" : "rack"));
  show(location.hash === "#console" ? "console" : "rack");

  document.addEventListener("console:status", (event) => {
    const state = event.detail || {};
    const power = typeof consolePower === "function" ? consolePower(state) : null;
    const bmc = typeof consoleFleetBmc === "function" ? consoleFleetBmc(state) : null;
    document.getElementById("rack-power").textContent = `Power ${power?.state || "unknown"}`;
    document.getElementById("rack-bmc").textContent = bmc?.state === "unreachable" ? "BMC unreachable"
      : bmc?.state === "attention" ? "BMC attention" : bmc ? "BMC online" : "BMC unconfigured";
  });
});
