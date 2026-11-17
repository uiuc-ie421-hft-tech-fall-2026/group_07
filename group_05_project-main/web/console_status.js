// Shared status for the management console.
// One poller gathers the read-only status endpoints and publishes the combined
// state as a "console:status" event; the top bar, Overview and Control views
// all render from that event instead of polling separately.

function consolePills(state) {
  const pills = [];
  const power = state.observation?.power?.state;
  pills.push({
    id: "power",
    value: power === "on" ? "On" : power === "off" ? "Off" : "Unknown",
    tone: power === "on" ? "ok" : power === "off" ? "off" : "unknown",
  });

  const video = state.observation?.video_health;
  pills.push({
    id: "video",
    value: !video ? "Unknown" : video.ok ? "Live" : typeof video.last_frame_age_s === "number" ? "Stale" : "No signal",
    tone: !video ? "unknown" : video.ok ? "ok" : "warn",
  });

  const netboot = state.netboot;
  const control = netboot?.controlStatus;
  pills.push({
    id: "netboot",
    value: !netboot ? "Unknown" : control === "failed" ? "Error"
      : control && control !== "idle" ? "Changing" : netboot.enabled ? "Enabled" : "Disabled",
    tone: !netboot ? "unknown" : control === "failed" ? "fault" : netboot.enabled ? "ok" : "off",
  });

  if (state.capabilities?.bmc === true) {
    const bmc = state.bmc;
    pills.push({
      id: "bmc",
      value: bmc === undefined ? "Checking" : !bmc ? "Unavailable"
        : bmc.reachable && !bmc.stale ? "Reachable" : bmc.reachable ? "Stale" : "Unreachable",
      tone: bmc === undefined ? "unknown" : !bmc ? "fault"
        : bmc.reachable && !bmc.stale ? "ok" : bmc.reachable ? "warn" : "fault",
    });
  }
  return pills;
}

function consoleMachineTitle(state) {
  const machines = Array.isArray(state.inventory?.machines) ? state.inventory.machines : [];
  const machine = machines[machines.length - 1];
  if (!machine || typeof machine.machine_id !== "string") return "Target not inventoried";
  const product = machine.system?.product || machine.board?.name;
  return typeof product === "string" && product ? `${machine.machine_id} · ${product}` : machine.machine_id;
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const pillList = document.getElementById("status-pills");
    const title = document.getElementById("machine-title");
    const panel = document.getElementById("control-panel");
    const overlay = document.getElementById("panel-overlay");
    const toggle = document.getElementById("toggle-panel");

    // On a wide screen the console sits beside the video and starts open;
    // on a narrow one it stays a drawer that app.js opens and closes.
    const wide = typeof matchMedia === "function" ? matchMedia("(min-width: 1100px)") : null;
    if (panel && wide) {
      if (wide.matches) panel.classList.add("open");
      wide.addEventListener("change", (event) => {
        panel.classList.toggle("open", event.matches);
        if (overlay) overlay.classList.remove("active");
      });
    }
    if (toggle && panel) {
      toggle.addEventListener("click", (event) => {
        if (!panel.classList.contains("open")) return;
        event.stopImmediatePropagation();
        panel.classList.remove("open");
        if (overlay) overlay.classList.remove("active");
      }, true);
    }

    const state = { observation: null, netboot: null, netdisk: null, capabilities: null,
                    bmc: undefined, inventory: null, lastAudit: null, me: null, updatedAt: null };

    async function getJson(path) {
      const response = await fetch(path, { credentials: "same-origin" });
      if (response.status === 401) {
        location.replace("/login.html?next=/");
        throw new Error("signed out");
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    }

    async function load(key, path) {
      try {
        state[key] = await getJson(path);
      } catch (error) {
        state[key] = null;
      }
    }

    function publish() {
      state.updatedAt = Date.now();
      if (pillList) {
        for (const pill of consolePills(state)) {
          const node = pillList.querySelector(`[data-pill="${pill.id}"]`);
          if (!node) continue;
          node.hidden = false;
          node.dataset.tone = pill.tone;
          const value = node.querySelector(".pill-value");
          if (value) value.textContent = pill.value;
        }
      }
      if (title) title.textContent = consoleMachineTitle(state);
      document.dispatchEvent(new CustomEvent("console:status", { detail: state }));
    }

    async function refreshFast() {
      await load("observation", "/api/agent/observation");
      publish();
    }

    async function refreshSlow() {
      const jobs = [
        load("netboot", "/api/netboot"),
        load("netdisk", "/api/netdisk/status"),
        load("inventory", "/api/inventory"),
        getJson("/api/audit?limit=1").then((entries) => {
          state.lastAudit = Array.isArray(entries) && entries.length ? entries[entries.length - 1] : null;
        }).catch(() => { state.lastAudit = null; }),
      ];
      if (state.capabilities?.bmc === true) jobs.push(load("bmc", "/api/bmc/health"));
      await Promise.all(jobs);
      publish();
    }

    // Other views ask for an immediate refresh after they change something.
    document.addEventListener("console:refresh", () => { refreshFast(); refreshSlow(); });

    (async () => {
      await Promise.all([load("capabilities", "/api/capabilities"), load("me", "/api/auth/me")]);
      await Promise.all([refreshFast(), refreshSlow()]);
      setInterval(() => { if (!document.hidden) refreshFast(); }, 3000);
      setInterval(() => { if (!document.hidden) refreshSlow(); }, 15000);
    })();
  });
}
