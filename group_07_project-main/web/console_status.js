// Shared status for the management console.
// One poller gathers the read-only status endpoints and publishes the combined
// state as a "console:status" event; the top bar, Overview and Control views
// all render from that event instead of polling separately.

function consoleFleetBmc(state) {
  const servers = state.fleet?.servers;
  return Array.isArray(servers) && servers.length === 1 ? servers[0] : null;
}

function consolePower(state) {
  const gpio = state.observation?.power;
  if (gpio?.state === "on" || gpio?.state === "off") return gpio;
  const bmc = state.bmc;
  if (bmc?.reachable === true && bmc.stale === false &&
      (bmc.power?.state === "on" || bmc.power?.state === "off")) {
    return { state: bmc.power.state, source: "bmc" };
  }
  const fleet = consoleFleetBmc(state);
  if (fleet && fleet.state !== "unreachable" && (fleet.power === "on" || fleet.power === "off")) {
    return { state: fleet.power, source: "ipmi" };
  }
  return gpio;
}

function consolePills(state) {
  const pills = [];
  const power = consolePower(state)?.state;
  pills.push({
    id: "power",
    value: power === "on" ? "On" : power === "off" ? "Off" : "Unknown",
    tone: power === "on" ? "ok" : power === "off" ? "off" : "unknown",
  });

  const video = state.observation?.video_health;
  pills.push({
    id: "video",
    value: state.bmcVideoSource ? "BMC link" : !video ? "Unknown" : video.ok ? "Live" : typeof video.last_frame_age_s === "number" ? "Stale" : "No signal",
    tone: state.bmcVideoSource ? "unknown" : !video ? "unknown" : video.ok ? "ok" : "warn",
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
  else if (consoleFleetBmc(state)) {
    const server = consoleFleetBmc(state);
    pills.push({ id: "bmc", value: server.state === "attention" ? "Needs attention"
      : server.state === "unreachable" ? "Unavailable" : server.state === "unknown" ? "Checking" : "Reachable",
      tone: server.state === "attention" ? "warn" : server.state === "unreachable" ? "fault"
        : server.state === "unknown" ? "unknown" : "ok" });
  }
  const alerts = consoleAlerts(state);
  pills.push({
    id: "alerts",
    value: alerts.length ? `${alerts.length} to review` : "All clear",
    tone: alerts.some((alert) => alert.severity === "fault") ? "fault" : alerts.length ? "warn" : "ok",
  });
  return pills;
}

// How the hub currently reaches the target. The BMC is preferred when it is
// verified and answering; otherwise the hub works as an IP-KVM through its own
// capture, emulated input and front-panel pins.
function consoleControlPath(state) {
  if (state.capabilities?.bmc !== true) {
    const server = consoleFleetBmc(state);
    if (server && server.state !== "unreachable" && server.state !== "unknown") {
      return { id: "fleet", label: "IPMI BMC monitoring", tone: server.state === "attention" ? "warn" : "ok",
               detail: "Power and health are read through the BMC. Remote video, input and power controls need separate setup." };
    }
    const ready = state.observation?.video_health?.ok === true ||
      state.observation?.input?.ready === true || state.capabilities?.gpio === true;
    return ready ? { id: "ipkvm", label: "IP-KVM", tone: "ok",
      detail: "The hub has at least one configured capture or control path." }
      : { id: "none", label: "No active control path", tone: "warn",
          detail: "BMC monitoring, video capture, input and front-panel pins are not ready." };
  }
  const bmc = state.bmc;
  if (bmc === undefined) {
    return { id: "pending", label: "Checking", tone: "unknown", detail: "Waiting for the BMC link" };
  }
  if (bmc && bmc.reachable === true && bmc.stale === false) {
    return bmc.powerControl === true
      ? { id: "bmc", label: "BMC + IP-KVM", tone: "ok",
          detail: "Power and telemetry go through the BMC. Video and input use the hub's capture and input emulator." }
      : { id: "bmc", label: "BMC + IP-KVM", tone: "ok",
          detail: "Telemetry comes from the BMC. Video, input and power still use the hub's capture and pins." };
  }
  return { id: "fallback", label: "IP-KVM fallback", tone: "warn",
           detail: "The BMC is not answering, so only capture, emulated input and front-panel pins are available." };
}

function consoleSensorTone(status) {
  const text = typeof status === "string" ? status.toLowerCase() : "";
  if (text.includes("crit") || text.includes("fail") || text.includes("fatal") || text === "error") return "fault";
  if (text.includes("warn") || text.includes("degrad")) return "warn";
  return "ok";
}

// Why the input emulator is not ready, by the observation's input.state
// (docs/HID-LINK.md). Worded as in services/kvm-monitor/monitor.py.
const CONSOLE_INPUT_EMULATOR_PROBLEMS = {
  closed: "The hub cannot open its link to the input emulator.",
  no_status: "The input emulator sends no status. Check that it is powered, that its GP0 is wired " +
    "to the hub's RX, and that it runs firmware 1.1 or later.",
  stale: "The input emulator stopped sending status.",
  not_enumerated: "The target has not enumerated the input emulator's USB keyboard and mouse.",
  not_receiving: "The input emulator does not receive the hub's frames. Check the wire from the " +
    "hub's TX to its GP1.",
};

// Only conditions that need a person. A quiet list means nothing was observed
// to be wrong, not that the machine is proven healthy. The hub monitor applies
// the same rules (services/kvm-monitor/monitor.py); both are checked against
// services/kvm-monitor/alert-cases.json.
function consoleAlerts(state) {
  const alerts = [];
  const add = (id, severity, title, detail, tab) => alerts.push({ id, severity, title, detail, tab });

  if (state.observation === null) {
    add("hub_status", "fault", "Hub status unavailable", "The hub did not return power and video status.");
  }
  const power = consolePower(state)?.state;
  const video = state.observation?.video_health;
  const hardware = state.observation?.hardware;
  if (!state.bmcVideoSource && video && video.ok === false && power !== "off") {
    add("video_stale", "warn", "No fresh video from the target",
        hardware?.capture_device === false ? "No video capture device is detected on the hub."
          : power === "on" ? "The target reports power on but frames are not arriving."
          : "Frames are not arriving and the power state is unknown.");
  }
  const input = state.observation?.input;
  if (!state.bmcVideoSource && input && input.ready === false) {
    add("input_unavailable", "warn", "Keyboard and mouse output unavailable",
        input.transport === "uart"
          ? CONSOLE_INPUT_EMULATOR_PROBLEMS[input.state] || CONSOLE_INPUT_EMULATOR_PROBLEMS.closed
          : hardware?.usb_udc_state === "not attached"
            ? "The hub USB device port is not attached to a target."
            : "The USB gadget endpoints on the hub are not open.", "control");
  }
  // A missing port only matters once netboot is switched on; the Overview row still notes it.
  if (state.netboot?.enabled && hardware?.netboot_interface && hardware.netboot_interface_present === false) {
    add("netboot_interface_missing", "warn", "Netboot interface missing",
        `${hardware.netboot_interface} is configured but not present on the hub.`, "boot");
  }
  if (state.netboot?.controlStatus === "failed") {
    add("netboot_failed", "fault", "Netboot change failed", state.netboot.controlError || "See the Boot section.", "boot");
  }
  if (state.netboot?.catalogStatus === "degraded") {
    add("netboot_catalog", "fault", "Boot catalog not loaded", state.netboot.catalogError || "See the Boot section.", "boot");
  }
  if (state.capabilities?.bmc === true && state.bmc !== undefined) {
    const bmc = state.bmc;
    if (!bmc || bmc.reachable !== true) {
      add("bmc_unreachable", "fault", "BMC unreachable", "Falling back to IP-KVM control only.", "monitoring");
    } else if (bmc.stale !== false) {
      add("bmc_stale", "warn", "BMC readings are stale", "The last successful poll is too old to trust.", "monitoring");
    } else {
      const sensors = Array.isArray(state.bmcSensors?.sensors) ? state.bmcSensors.sensors : [];
      const flagged = sensors
        .map((sensor) => ({ sensor, tone: consoleSensorTone(sensor?.status) }))
        .filter((item) => item.tone !== "ok")
        .sort((a, b) => (a.tone === "fault" ? 0 : 1) - (b.tone === "fault" ? 0 : 1));
      for (const { sensor, tone } of flagged.slice(0, 5)) {
        const reading = typeof sensor.value === "number" ? `${sensor.value} ${sensor.unit || ""}`.trim() : "no reading";
        const name = sensor.name || sensor.id || "Sensor";
        add(`sensor:${sensor.id || name}`, tone, `${name} ${String(sensor.status).toLowerCase()}`,
            `BMC reports ${reading}.`, "monitoring");
      }
      if (flagged.length > 5) {
        add("sensors_more", "warn", `${flagged.length - 5} more sensor(s) flagged`, "Open the BMC section for the full list.", "monitoring");
      }
    }
  }
  else {
    const server = consoleFleetBmc(state);
    if (server?.state === "attention") {
      for (const item of (server.attention || []).slice(0, 5)) {
        add("fleet_bmc_attention", "warn", `BMC: ${item}`, `Reported by ${server.name}.`, "monitoring");
      }
    } else if (server?.state === "unreachable") {
      add("fleet_bmc_unreachable", "fault", "BMC monitoring unavailable", server.error || "The IPMI poll failed.", "monitoring");
    }
  }
  const finding = state.observation?.memory_finding;
  if (finding && typeof finding.confidence === "number" && finding.confidence >= 0.7) {
    add("memory_finding", "fault", `Memory finding at ${finding.slot_label || "an unknown slot"}`,
        `Recorded ${finding.recorded_at || "at an unknown time"} with confidence ${finding.confidence.toFixed(2)}.`,
        "diagnose");
  }
  return alerts.sort((a, b) => (a.severity === "fault" ? 0 : 1) - (b.severity === "fault" ? 0 : 1));
}

// Whether the hub monitor is running and who it will tell. Stale state means
// the service stopped: it rewrites its state file on every poll.
function consoleMonitorStatus(alertsState, nowMs) {
  if (!alertsState || alertsState.running !== true || typeof alertsState.updated_at_unix_ms !== "number") {
    return { running: false, tone: "warn", label: "Not running",
             detail: "Problems are only seen while someone has this console open." };
  }
  const poll = typeof alertsState.poll_s === "number" ? alertsState.poll_s : 15;
  const ageS = (nowMs - alertsState.updated_at_unix_ms) / 1000;
  if (ageS > poll * 3 + 30) {
    return { running: false, tone: "warn", label: "Stopped",
             detail: `Last check ${Math.round(ageS / 60)} min ago. Problems are only seen while this console is open.` };
  }
  const channels = Array.isArray(alertsState.channels) ? alertsState.channels : [];
  const delivery = alertsState.last_delivery?.results;
  const failed = delivery && typeof delivery === "object"
    ? Object.entries(delivery).filter(([, result]) => result !== "ok").map(([name]) => name) : [];
  if (!channels.length) {
    return { running: true, tone: "warn", label: "Watching, no one notified",
             detail: "No webhook or email is configured, so alerts are recorded but not sent." };
  }
  if (failed.length) {
    return { running: true, tone: "fault", label: "Notifications failing",
             detail: `The last delivery failed for ${failed.join(", ")}.` };
  }
  return { running: true, tone: "ok", label: "Watching",
           detail: `Notifies via ${channels.map((channel) => channel.replace("webhook:", "")).join(", ")}; checks every ${poll} s.` };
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

    const state = { observation: null, triagePreview: null, netboot: null, netdisk: null, capabilities: null, fleet: null, alerts: null,
                    bmc: undefined, bmcSensors: null, inventory: null, lastAudit: null, me: null, updatedAt: null };
    let previewLoadedAt = 0;

    // poll.js: shared timing (hidden-tab pause, performance mode) and one shared answer for the
    // documents several modules read at load. Absent (unit tests), plain timers and fetches.
    const poll = typeof kvmPoll !== "undefined" ? kvmPoll : null;
    const SHARED = new Set(["/api/capabilities", "/api/auth/me", "/hub/api/fleet"]);

    async function getJson(path) {
      if (poll && SHARED.has(path)) {
        try {
          return await poll.getJson(path);
        } catch (error) {
          if (error.status === 401) location.replace("/login.html?next=/");
          throw error;
        }
      }
      const response = await fetch(path, { credentials: "same-origin" });
      if (response.status === 401) {
        location.replace("/login.html?next=/");
        throw new Error("signed out");
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      return response.json();
    }

    // state.failed names the reads whose last attempt failed (their value is then null), so a view
    // can tell "not loaded yet" from "the hub did not answer".
    state.failed = {};
    async function load(key, path) {
      try {
        state[key] = await getJson(path);
        delete state.failed[key];
        return true;
      } catch (error) {
        state[key] = null;
        state.failed[key] = true;
        return false;
      }
    }

    function publish() {
      state.bmcVideoSource = typeof window !== "undefined" && window.__bmcVideoSource === true;
      state.bmcVideoViewOnly = state.bmcVideoSource && window.__bmcVideoViewOnly === true;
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
    document.addEventListener("bmc:source", publish);

    async function refreshFast() {
      const ok = await load("observation", "/api/agent/observation");
      publish();
      return ok;  // false: the poller backs off while the hub does not answer
    }

    async function refreshSlow() {
      // A failed check at load is not an answer: keep asking until the hub says what it has,
      // otherwise BMC health, sensors and BMC power routing stay off until the page is reloaded.
      if (!state.capabilities) await load("capabilities", "/api/capabilities");
      const jobs = [
        load("netboot", "/api/netboot"),
        load("netdisk", "/api/netdisk/status"),
        load("inventory", "/api/inventory"),
        load("fleet", "/hub/api/fleet"),
        load("alerts", "/api/alerts"),
        getJson("/api/audit?limit=1").then((entries) => {
          state.lastAudit = Array.isArray(entries) && entries.length ? entries[entries.length - 1] : null;
        }).catch(() => { state.lastAudit = null; }),
      ];
      if (Date.now() - previewLoadedAt >= 60000) {
        jobs.push(load("triagePreview", "/hub/api/agent/playbook/preview").then(() => {
          previewLoadedAt = Date.now();
        }));
      }
      if (state.capabilities?.bmc === true) {
        jobs.push(load("bmc", "/api/bmc/health"), load("bmcSensors", "/api/bmc/sensors"));
      }
      await Promise.all(jobs);
      publish();
    }

    // Other views ask for an immediate refresh after they change something.
    document.addEventListener("console:refresh", () => {
      previewLoadedAt = 0;
      refreshFast();
      refreshSlow();
    });

    (async () => {
      await Promise.all([load("capabilities", "/api/capabilities"), load("me", "/api/auth/me")]);
      await Promise.all([refreshFast(), refreshSlow()]);
      if (poll) {
        // Paused while the tab is hidden; 3x slower in performance mode.
        poll.every(3000, refreshFast);
        poll.every(15000, refreshSlow);
      } else {
        setInterval(() => { if (!document.hidden) refreshFast(); }, 3000);
        setInterval(() => { if (!document.hidden) refreshSlow(); }, 15000);
      }
    })();
  });
}
