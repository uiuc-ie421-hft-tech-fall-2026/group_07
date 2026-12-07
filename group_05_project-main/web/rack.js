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
  const model = document.querySelector(".rack-model");
  const reset = document.getElementById("rack-reset");
  if (!rack || !consoleView || !server || !open || !back) return;

  // Orbit stays bounded so the front panel remains visible and selectable.
  let yaw = -19, pitch = 4, scale = 1, panX = 0, panY = 0;
  let pointer = null;
  let suppressSelection = false;
  let alertSignature = null;
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  function renderCamera() {
    model.style.setProperty("--orbit-y", `${yaw}deg`);
    model.style.setProperty("--orbit-x", `${pitch}deg`);
    model.style.setProperty("--rack-scale", String(scale));
    model.style.setProperty("--pan-x", `${panX}px`);
    model.style.setProperty("--pan-y", `${panY}px`);
  }
  scene.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 || event.target.closest("#rack-reset")) return;
    pointer = { id: event.pointerId, x: event.clientX, y: event.clientY,
      yaw, pitch, panX, panY, pan: event.shiftKey, moved: false };
    scene.setPointerCapture(event.pointerId);
    scene.classList.add("dragging");
  });
  scene.addEventListener("pointermove", (event) => {
    if (!pointer || event.pointerId !== pointer.id) return;
    const dx = event.clientX - pointer.x, dy = event.clientY - pointer.y;
    if (Math.abs(dx) + Math.abs(dy) > 5) pointer.moved = true;
    if (!pointer.moved) return;
    if (pointer.pan) {
      panX = clamp(pointer.panX + dx, -110, 110);
      panY = clamp(pointer.panY + dy, -85, 85);
    } else {
      yaw = clamp(pointer.yaw + dx * 0.32, -58, 58);
      pitch = clamp(pointer.pitch - dy * 0.26, -20, 22);
    }
    renderCamera();
  });
  function endOrbit(event) {
    if (!pointer || event.pointerId !== pointer.id) return;
    suppressSelection = pointer.moved;
    pointer = null;
    scene.classList.remove("dragging");
  }
  scene.addEventListener("pointerup", endOrbit);
  scene.addEventListener("pointercancel", endOrbit);
  scene.addEventListener("click", (event) => {
    if (!suppressSelection) return;
    event.preventDefault(); event.stopPropagation(); suppressSelection = false;
  }, true);
  scene.addEventListener("wheel", (event) => {
    event.preventDefault();
    scale = clamp(scale - Math.sign(event.deltaY) * 0.08, 0.75, 1.4);
    renderCamera();
  }, { passive: false });
  reset.addEventListener("click", () => { yaw = -19; pitch = 4; scale = 1; panX = 0; panY = 0; renderCamera(); });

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
    hint.textContent = `${rackName.textContent} selected. Open its live status and remote console.`;
  });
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
