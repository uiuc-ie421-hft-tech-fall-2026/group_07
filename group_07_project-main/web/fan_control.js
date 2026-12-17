// BMC tab: adaptive fan control. The hub's BMC sidecar computes a duty per
// fan zone from the BMC's temperatures; this view shows its recommendations,
// who is in control, and lets an operator change mode and profile.

const FAN_MODES = {
  bmc: { label: "BMC decides", note: "The BMC's own fan mode is in charge. The hub only reports." },
  advise: { label: "Advise only", note: "The hub works out what it would set, but writes nothing to the BMC." },
  auto: { label: "Hub controls", note: "The hub sets each zone's duty. Stale telemetry, a failed write or the sidecar stopping hands the fans back to the BMC." },
};

function fanSummary(state) {
  if (!state || typeof state !== "object") return { text: "Fan control unavailable", tone: "unknown" };
  if (state.fault) return { text: state.fault, tone: "fault" };
  const mode = FAN_MODES[state.mode] ? FAN_MODES[state.mode].label : "Unknown mode";
  const parts = [mode, `${state.profile || "balanced"} profile`];
  if (state.engaged && state.bmc_mode) parts.push(`BMC was in ${state.bmc_mode} mode`);
  if (typeof state.fan_power_pct === "number" && state.mode !== "bmc") {
    parts.push(`fan power about ${state.fan_power_pct} % of full speed`);
  }
  if (state.override) return { text: `${parts.join(" · ")} · full speed: ${state.override}`, tone: "warn" };
  return { text: parts.join(" · "), tone: state.mode === "auto" && state.engaged ? "ok" : "unknown" };
}

// One row per zone: what the hub set (auto) or would set (otherwise), and why.
function fanZoneRows(state) {
  if (!Array.isArray(state?.zones)) return [];
  const verb = state.mode === "auto" && state.engaged ? "" : state.mode === "bmc" ? "Suggests " : "Would set ";
  return state.zones.map((zone) => {
    const duty = typeof zone?.duty === "number" ? zone.duty : null;
    const hottest = zone?.hottest;
    const over = hottest && typeof hottest.value === "number" && typeof hottest.limit === "number"
      && hottest.value >= hottest.limit;
    return {
      label: typeof zone?.label === "string" ? zone.label : `Zone ${zone?.zone}`,
      value: duty === null ? "—" : `${verb}${duty} %`,
      duty,
      detail: typeof zone?.reason === "string" ? zone.reason : "No reading yet",
      tone: duty === null ? "unknown" : over || duty === 100 ? "warn" : "ok",
    };
  });
}

// Which mode buttons can be used, with the reason when one cannot.
function fanModeAvailability(state, role) {
  const result = {};
  for (const mode of Object.keys(FAN_MODES)) result[mode] = { enabled: true, reason: "" };
  if (role === "viewer") {
    // kvm-web refuses a viewer's POST /api/bmc/fans; say so instead of offering the buttons.
    for (const mode of Object.keys(FAN_MODES)) {
      result[mode] = { enabled: false, reason: "Only an operator or admin can change the fan settings." };
    }
  } else if (!state?.control_enabled) {
    result.auto = { enabled: false, reason: "Set FAN_CONTROL=1 in /etc/kvm/bmc.conf on the hub to allow this." };
  } else if (role !== "admin") {
    result.auto = { enabled: false, reason: "Only an admin can hand the fans to the hub." };
  }
  return result;
}

function describeFanError(status, payload) {
  const code = payload && typeof payload.error === "string" ? payload.error : "";
  const known = {
    fan_control_disabled: "Fan control is switched off in the hub's BMC configuration (FAN_CONTROL=0).",
    forbidden: "Only an admin can hand the fans to the hub.",
    bmc_unavailable: "The BMC sidecar did not answer.",
    fans_unavailable: "Fan control is not running on the hub.",
  };
  if (code === "fan_duty_unsupported") {
    return "This BMC does not take the hub's fan duty writes, so the hub can only advise"
      + (payload.detail ? `: ${payload.detail}` : ".");
  }
  return known[code] || (payload && payload.message) || `Request failed (HTTP ${status}).`;
}

// The server a suggestion or plan is for, as its BMC reports it:
// "x10 (Supermicro X10DRU-i+, GUID …, BMC 10.0.0.10)".
function describeMachine(machine) {
  if (!machine) return "an unknown server";
  const facts = [[machine.manufacturer, machine.board].filter(Boolean).join(" "),
    machine.guid ? `GUID ${machine.guid}` : machine.serial ? `serial ${machine.serial}` : "",
    machine.host ? `BMC ${machine.host}` : ""].filter(Boolean);
  return `${machine.target || "the sidecar's server"}${facts.length ? ` (${facts.join(", ")})` : ""}`;
}

// The tuning suggestion (kvm-hub's /hub/api/thermal/suggest): the server it is for, its reasons and
// notes, and whether this person may put it up for an admin's approval.
function tuningView(data, role) {
  const suggestion = data && data.suggestion;
  if (!suggestion) return { lines: ["No suggestion available."], propose: false, reason: "", toggle: false };
  const server = data.machine ? `For ${describeMachine(data.machine)}`
    : `Server not confirmed: ${data.machine_error || "the BMC did not say which server it is"}`;
  const lines = [server, ...(suggestion.reasons || []), ...(suggestion.warnings || []).map((text) => `Note: ${text}`)];
  let reason = "";
  if (suggestion.status !== "change") reason = "Nothing to propose.";
  else if (!data.machine) reason = "The hub cannot tell which server the fan controller is on.";
  else if (!data.mode_enabled) reason = role === "admin" ? "Allow tuning proposals first." : "Fan tuning is off; an admin can allow it.";
  else if (role !== "admin" && role !== "operator") reason = "Only an operator or admin can propose a change.";
  return { lines, propose: !reason, reason, toggle: role === "admin", enabled: Boolean(data.mode_enabled) };
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", async () => {
  const container = document.getElementById("fan-control");
  const summary = document.getElementById("fan-summary");
  const note = document.getElementById("fan-mode-note");
  const zonesList = document.getElementById("fan-zones");
  const warningsList = document.getElementById("fan-warnings");
  const decisionsList = document.getElementById("fan-decisions");
  const profile = document.getElementById("fan-profile");
  const buttons = [...document.querySelectorAll("[data-fan-mode]")];
  if (!container || !summary || !zonesList || !buttons.length) return;

  let state = null;
  let role = null;
  let busy = false;
  let message = null;
  // Bumped by every change the operator sends, so a poll that started earlier cannot land
  // after the change and show the old mode again.
  let generation = 0;

  // poll.js (absent in unit tests): shared load-time reads, hidden-tab pause, performance mode.
  const poll = typeof kvmPoll !== "undefined" ? kvmPoll : null;
  async function getJson(path) {
    if (poll && (path === "/api/capabilities" || path === "/api/auth/me")) return poll.getJson(path);
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  // A failed check is not an answer: take it from the console's status poll, which keeps asking.
  function capabilitiesFromStatus() {
    return new Promise((resolve) => {
      let done = false;
      document.addEventListener("console:status", (event) => {
        if (done || !event.detail?.capabilities) return;
        done = true;
        resolve(event.detail.capabilities);
      });
    });
  }

  let capabilities = null;
  try {
    capabilities = await getJson("/api/capabilities");
  } catch (error) {
    capabilities = await capabilitiesFromStatus();
  }
  if (capabilities?.bmc !== true) return;
  try {
    role = (await getJson("/api/auth/me"))?.role || null;
  } catch (error) {
    role = null;
  }

  function item(list, className, textValue, tone) {
    const node = document.createElement("li");
    if (tone) node.dataset.tone = tone;
    const span = document.createElement("span");
    span.className = className;
    span.textContent = textValue;
    node.appendChild(span);
    list.appendChild(node);
    return node;
  }

  function confirmAuto() {
    const dialog = document.getElementById("confirm-dialog");
    const body = "The hub will switch the BMC to full fan mode and set each zone's duty itself, as low as the "
      + "profile allows while temperatures stay under target. The BMC gets control back if telemetry goes stale, "
      + "a write fails or the sidecar stops.";
    if (!dialog || typeof dialog.showModal !== "function") return Promise.resolve(confirm(`Hand the fans to the hub?\n\n${body}`));
    document.getElementById("confirm-title").textContent = "Hand the fans to the hub?";
    document.getElementById("confirm-body").textContent = body;
    const field = document.getElementById("confirm-text-field");
    if (field) field.hidden = true;
    const accept = document.getElementById("confirm-accept");
    const cancel = document.getElementById("confirm-cancel");
    accept.textContent = "Hub controls fans";
    accept.disabled = false;
    dialog.dataset.danger = "false";
    return new Promise((resolve) => {
      const onCancel = () => dialog.close("cancel");
      const onClose = () => {
        cancel.removeEventListener("click", onCancel);
        dialog.removeEventListener("close", onClose);
        resolve(dialog.returnValue === "accept");
      };
      cancel.addEventListener("click", onCancel);
      dialog.addEventListener("close", onClose);
      dialog.returnValue = "";
      dialog.showModal();
      cancel.focus();
    });
  }

  function render() {
    if (!state) return;
    container.hidden = false;
    const headline = message || fanSummary(state);
    summary.textContent = headline.text;
    summary.dataset.tone = headline.tone;
    const available = fanModeAvailability(state, role);
    for (const button of buttons) {
      const mode = button.dataset.fanMode;
      button.setAttribute("aria-pressed", String(state.mode === mode));
      button.disabled = busy || !available[mode]?.enabled;
      button.title = available[mode]?.reason || "";
    }
    if (profile) {
      profile.value = state.profile || "balanced";
      profile.disabled = busy || role === "viewer";
    }
    if (note) {
      const reason = state.mode !== "auto" && available.auto.reason ? ` ${available.auto.reason}` : "";
      note.textContent = `${FAN_MODES[state.mode]?.note || ""}${reason} Lowest duty: ${state.min_duty ?? "?"} %.`;
    }
    zonesList.replaceChildren();
    for (const row of fanZoneRows(state)) {
      const node = item(zonesList, "fan-zone-name", row.label, row.tone);
      const meter = document.createElement("span");
      meter.className = "fan-meter";
      const fill = document.createElement("span");
      fill.className = "fan-meter-fill";
      fill.style.width = `${row.duty ?? 0}%`;
      meter.appendChild(fill);
      const value = document.createElement("span");
      value.className = "fan-zone-value";
      value.textContent = row.value;
      const detail = document.createElement("span");
      detail.className = "fan-zone-detail";
      detail.textContent = row.detail;
      node.append(meter, value, detail);
    }
    if (warningsList) {
      warningsList.replaceChildren();
      for (const warning of Array.isArray(state.warnings) ? state.warnings : []) {
        const node = item(warningsList, "record-title", warning.text || "Fan speed is unstable", "warn");
        if (warning.command) {
          const code = document.createElement("code");
          code.className = "record-meta";
          code.textContent = warning.command;
          node.appendChild(code);
        }
      }
    }
    if (decisionsList) {
      decisionsList.replaceChildren();
      for (const decision of Array.isArray(state.decisions) ? state.decisions : []) {
        const when = typeof decision.at === "number" ? new Date(decision.at * 1000).toLocaleTimeString() : "";
        const node = item(decisionsList, "record-meta", when,
          decision.kind === "fault" ? "fault" : decision.kind === "release" ? "warn" : undefined);
        const title = document.createElement("span");
        title.className = "record-title";
        title.textContent = decision.text || "";
        node.appendChild(title);
      }
      if (!decisionsList.children.length) item(decisionsList, "record-meta", "No changes yet.");
    }
  }

  async function refresh() {
    if (busy) return;  // a change is on its way; its answer is the newer state
    const started = generation;
    let next;
    try {
      next = await getJson("/api/bmc/fans");
    } catch (error) {
      if (started !== generation) return;
      state = null;
      container.hidden = false;
      summary.textContent = `Fan control unavailable: ${error.message}`;
      summary.dataset.tone = "unknown";
      zonesList.replaceChildren();
      return;
    }
    if (started !== generation) return;
    state = next;
    render();
  }

  async function send(settings) {
    generation += 1;
    busy = true;
    message = null;
    render();
    try {
      const response = await fetch("/api/bmc/fans", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(settings),
      });
      let payload = null;
      try { payload = await response.json(); } catch (error) { payload = null; }
      if (response.ok && payload && Array.isArray(payload.zones)) {
        state = payload;
      } else {
        message = { text: describeFanError(response.status, payload), tone: "fault" };
      }
    } catch (error) {
      message = { text: `Fan settings not sent: ${error.message}`, tone: "fault" };
    } finally {
      busy = false;
      render();
      if (message) setTimeout(() => { message = null; render(); }, 8000);
    }
  }

  for (const button of buttons) {
    button.addEventListener("click", async () => {
      const mode = button.dataset.fanMode;
      if (!state || mode === state.mode) return;
      if (mode === "auto" && !(await confirmAuto())) return;
      send({ mode });
    });
  }
  if (profile) profile.addEventListener("change", () => send({ profile: profile.value }));

  // Tuning: read the hub's suggestion when the section is opened; propose it for an admin's approval.
  const tuning = document.getElementById("fan-tuning");
  const tuningText = document.getElementById("fan-tuning-text");
  const tuningPropose = document.getElementById("fan-tuning-propose");
  const tuningAllow = document.getElementById("fan-tuning-allow");
  let tuningData = null;
  async function hubApi(path, method, body) {
    const response = await fetch(`/hub/api/${path}`, {
      method: method || "GET", credentials: "same-origin",
      headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined,
    });
    let payload = null;
    try { payload = await response.json(); } catch (error) { payload = null; }
    if (!response.ok) throw new Error((payload && payload.error) || `HTTP ${response.status}`);
    return payload;
  }
  function renderTuning(extra) {
    const view = tuningView(tuningData, role);
    tuningText.replaceChildren();
    for (const line of extra ? [extra] : view.lines) item(tuningText, "record-title", line);
    if (tuningPropose) {
      tuningPropose.disabled = !view.propose;
      tuningPropose.title = view.reason;
    }
    if (tuningAllow) {
      tuningAllow.hidden = !view.toggle;
      tuningAllow.checked = view.enabled;
    }
  }
  async function loadTuning() {
    try {
      tuningData = await hubApi("thermal/suggest");
      renderTuning();
    } catch (error) {
      tuningData = null;
      renderTuning(`No suggestion: ${error.message}`);
    }
  }
  if (tuning && tuningText) {
    tuning.addEventListener("toggle", () => { if (tuning.open) loadTuning(); });
    if (tuningPropose) tuningPropose.addEventListener("click", async () => {
      tuningPropose.disabled = true;
      try {
        await hubApi("thermal/plans", "POST", {});
        renderTuning("Proposed. An admin approves or declines it on the Hub page.");
      } catch (error) {
        renderTuning(`Not proposed: ${error.message}`);
      }
    });
    if (tuningAllow) tuningAllow.addEventListener("change", async () => {
      try {
        await hubApi("thermal/mode", "PUT", { enabled: tuningAllow.checked });
      } catch (error) {
        renderTuning(`Not changed: ${error.message}`);
        return;
      }
      loadTuning();
    });
  }

  refresh();
  // The fan block sits in the BMC tab: poll only while that tab is on screen, and refresh at once
  // when it is opened again.
  if (poll) {
    poll.every(5000, refresh, { when: () => poll.panelShown("monitoring"), wakeOn: ["console:tab", "rack:view"] });
  } else {
    setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  }
});
