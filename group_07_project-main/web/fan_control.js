// BMC tab: adaptive fan control. The hub's BMC sidecar computes a duty per
// fan zone from the BMC's temperatures; this view shows its recommendations,
// who is in control, and lets an operator change mode and profile.

const FAN_MODES = {
  bmc: { label: "BMC decides", note: "The BMC's own fan mode is in charge. The hub only reports." },
  advise: { label: "Advise only", note: "The hub works out what it would set, but writes nothing to the BMC." },
  auto: { label: "Hub controls", note: "The hub sets each zone's duty. Stale telemetry, a failed write or the sidecar stopping hands the fans back to the BMC." },
};

function unixTime(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "unknown time";
  return new Date(value * 1000).toLocaleString();
}

function sampleAge(seconds) {
  if (typeof seconds !== "number" || !Number.isFinite(seconds)) return "age unknown";
  if (seconds < 1) return "just read";
  if (seconds < 90) return `${Math.round(seconds)} s old`;
  return `${Math.round(seconds / 60)} min old`;
}

function identityText(identity) {
  if (!identity || typeof identity !== "object") return "unknown identity";
  const facts = [
    [identity.manufacturer, identity.board].filter(Boolean).join(" "),
    identity.guid ? `GUID ${identity.guid}` : identity.serial ? `serial ${identity.serial}` : "",
    identity.host ? `BMC ${identity.host}` : "",
    identity.driver || identity.backend || "",
  ].filter(Boolean);
  return facts.length ? facts.join(", ") : "unknown identity";
}

// Evidence behind the control display. The important distinction is evidence,
// not optimism: a requested restore, the latest mode readback, and a confirmed
// matching readback are separate facts, each bound to the sidecar target.
function fanEvidenceRows(state) {
  if (!state || typeof state !== "object") return [];
  const rows = [];
  const sidecar = state.sidecar && typeof state.sidecar === "object" ? state.sidecar : {};
  const target = [
    sidecar.host ? `BMC ${sidecar.host}` : "",
    sidecar.protocol ? `${sidecar.protocol} telemetry` : "",
    sidecar.backend ? `${sidecar.backend} fan backend` : "",
    sidecar.driver && sidecar.driver !== sidecar.backend ? `${sidecar.driver} driver` : "",
  ].filter(Boolean).join(" · ");
  const sampleAt = sidecar.last_good_sample_at || sidecar.observed_at || state.observed_at;
  const sampleBits = [];
  if (sampleAt) sampleBits.push(`last good sample ${sampleAt} (${sampleAge(sidecar.sample_age_s)})`);
  else sampleBits.push("no good telemetry sample yet");
  if (sidecar.stale) sampleBits.push("stale");
  if (sidecar.error) sampleBits.push(sidecar.error);
  rows.push({
    label: "Selected sidecar",
    value: target || "unknown target",
    detail: sampleBits.join(" · "),
    tone: target && !sidecar.stale ? "ok" : "warn",
  });

  const owner = state.controller_owner;
  let ownerValue = "Unknown";
  let ownerDetail = "Automatic fan writes are suppressed until matching evidence arrives.";
  let ownerTone = "warn";
  if (owner === "hub") {
    if (state.closed_loop_active === true) {
      ownerValue = "Hub — closed loop active";
      ownerDetail = "Full mode was confirmed at takeover and the last control step used fresh telemetry. Fan mode is not re-read every poll; duty numbers are acknowledged commands, not measured fan duty.";
      ownerTone = "ok";
    } else {
      ownerValue = "Hub — control input stale";
      ownerDetail = "Hub ownership is evidenced, but fresh telemetry is missing, so no new closed-loop duty is being written.";
      ownerTone = "warn";
    }
  } else if (owner === "bmc") {
    if (state.last_confirmed_current === true && state.last_confirmed_mode) {
      ownerValue = "BMC — hand-back confirmed";
      ownerDetail = `${state.last_confirmed_mode} mode was confirmed at ${unixTime(state.last_confirmed_at)}. The hub is not writing duties.`;
      ownerTone = "ok";
    } else {
      ownerValue = "BMC / not the hub";
      ownerDetail = "The hub is not writing duties. No current matching mode confirmation is available, so external ownership remains unverified.";
      ownerTone = "unknown";
    }
  } else if (state.control_suppressed_reason) {
    const end = /[.!?]$/.test(state.control_suppressed_reason) ? "" : ".";
    ownerDetail = `${state.control_suppressed_reason}${end} Automatic fan writes are suppressed.`;
  }
  rows.push({ label: "Controller owner", value: ownerValue, detail: ownerDetail, tone: ownerTone });

  if (state.owner && typeof state.owner === "object") {
    const mismatch = state.owner_matches_target === false || state.ownership_blocked === true;
    const boundAt = typeof state.target_identity_at === "number"
      ? ` Target identity evidence was read at ${unixTime(state.target_identity_at)}.`
      : " No fresh hardware identity read is available; the host/backend binding is shown.";
    rows.push({
      label: "Ownership record",
      value: identityText(state.owner),
      detail: (mismatch
        ? "This record does not match the selected sidecar target; control is suppressed and the original BMC must be checked directly."
        : "Hub ownership or recovery evidence for the selected sidecar target.") + boundAt,
      tone: mismatch ? "fault" : "ok",
    });
  } else {
    rows.push({
      label: "Ownership record",
      value: state.ownership_blocked ? "damaged or uncertain" : "no hub ownership record",
      detail: state.ownership_blocked
        ? "The recovery record cannot be trusted for this target; automatic control is suppressed."
        : "The hub is not holding a fan takeover or unresolved recovery record.",
      tone: state.ownership_blocked ? "fault" : "unknown",
    });
  }

  if (state.restore_pending) {
    rows.push({
      label: "Restore",
      value: state.restore_target ? `pending — ${state.restore_target}` : "pending — target unknown",
      detail: `Requested at ${unixTime(state.restore_requested_at)}. A mode write or write attempt is not confirmation; automatic control stays suppressed until fresh readback matches.`,
      tone: "warn",
    });
  } else if (state.restore_target && state.restore_confirmed_at) {
    rows.push({
      label: "Restore",
      value: `confirmed — ${state.restore_target}`,
      detail: `Matching mode readback at ${unixTime(state.restore_confirmed_at)}.`,
      tone: "ok",
    });
  } else {
    rows.push({ label: "Restore", value: "no hand-back pending", detail: "No restoration request is active.", tone: "unknown" });
  }

  const observed = state.observed_mode
    ? `${state.observed_mode} at ${unixTime(state.observed_mode_at)}`
    : "never read";
  let confirmedDetail = "No requested takeover or hand-back has been confirmed.";
  let modeTone = state.observed_mode ? "unknown" : "warn";
  const confirmedIdentity = identityText(state.last_confirmed_owner);
  if (state.last_confirmed_mode && state.last_confirmed_current === true) {
    confirmedDetail = `Last confirmed requested mode: ${state.last_confirmed_mode} at ${unixTime(state.last_confirmed_at)}, bound to this target (${confirmedIdentity}).`;
    modeTone = "ok";
    if (state.restore_pending) {
      confirmedDetail += " It does not confirm the pending hand-back.";
      modeTone = "warn";
    }
  } else if (state.last_confirmed_mode) {
    confirmedDetail = `Last confirmed requested mode: ${state.last_confirmed_mode} at ${unixTime(state.last_confirmed_at)}, but that evidence belongs to a former or unbound target (${confirmedIdentity}), not this sidecar.`;
    modeTone = "warn";
  }
  rows.push({ label: "Mode readback", value: observed, detail: confirmedDetail, tone: modeTone });
  return rows;
}

function matchingFanLabelEntry(labels, fanId, fanName) {
  if (!labels || typeof labels !== "object") return null;
  const candidates = [fanName, fanId]
    .filter((value) => typeof value === "string" && value.trim())
    .map((value) => value.trim());
  for (const key of candidates) {
    if (typeof labels[key] === "string" && labels[key].trim()) return { key, label: labels[key].trim() };
  }
  const lowerSet = new Set(candidates.map((value) => value.toLowerCase()));
  for (const [key, value] of Object.entries(labels)) {
    if (lowerSet.has(key.toLowerCase()) && typeof value === "string" && value.trim()) {
      return { key, label: value.trim() };
    }
  }
  return null;
}

function formatFanWarningText(warning, labels) {
  const base = warning?.text || "Fan speed is unstable";
  const match = matchingFanLabelEntry(labels, warning?.fan, warning?.name);
  const raw = (typeof warning?.name === "string" && warning.name.trim())
    || match?.key
    || (typeof warning?.fan === "string" && warning.fan.trim())
    || "";
  if (!match || !raw || match.label === raw) return base;
  return `${match.label} (${raw}) — ${base}`;
}

function fanSummary(state, labels) {
  if (!state || typeof state !== "object") return { text: "Fan control unavailable", tone: "unknown" };
  if (state.fault) return { text: state.fault, tone: "fault" };
  const mode = FAN_MODES[state.mode] ? FAN_MODES[state.mode].label : "Unknown mode";
  const parts = [mode, `${state.profile || "balanced"} profile`];
  if (state.engaged && state.bmc_mode) parts.push(`pre-takeover mode ${state.bmc_mode}`);
  if (state.controller_owner === "hub") {
    parts.push(state.closed_loop_active ? "hub closed-loop active" : "hub ownership evidenced; control input stale");
  } else if (state.controller_owner === "unknown") {
    parts.push("control owner unknown");
  } else if (state.controller_owner === "bmc") {
    parts.push(state.last_confirmed_current === true && state.last_confirmed_mode
      ? `hand-back confirmed (${state.last_confirmed_mode})` : "hub not controlling");
  }
  if (state.restore_pending) {
    parts.push(`restore ${state.restore_target ? `to ${state.restore_target} ` : ""}pending`);
  }
  if (state.sidecar?.stale) parts.push("telemetry stale");
  if (typeof state.fan_power_pct === "number" && state.mode !== "bmc") {
    parts.push(`fan power about ${state.fan_power_pct} % of full speed`);
  }
  if (state.override) {
    const rawToken = typeof state.override === "string" ? state.override.split(/\s+/)[0] : "";
    const match = matchingFanLabelEntry(labels, rawToken, rawToken);
    const detail = match && rawToken && match.label !== rawToken
      ? `${match.label} (${rawToken}) — ${state.override}` : state.override;
    parts.push(`full speed: ${detail}`);
  }
  const uncertain = state.restore_pending || state.controller_owner === "unknown"
    || state.control_suppressed === true;
  const tone = state.override || uncertain || state.sidecar?.stale ? "warn"
    : (state.controller_owner === "hub" && state.closed_loop_active)
      || (state.controller_owner === "bmc" && state.last_confirmed_current === true) ? "ok" : "unknown";
  return { text: parts.join(" · "), tone };
}

// One row per zone: the controller's computed target, never a claim that the
// raw duty command is a measured fan speed or proof that the loop is active.
function fanZoneRows(state) {
  if (!Array.isArray(state?.zones)) return [];
  const closedLoop = state.controller_owner === "hub" && state.closed_loop_active === true;
  const verb = closedLoop ? "Loop target " : state.mode === "bmc" ? "Suggests " : "Would set ";
  return state.zones.map((zone) => {
    const duty = typeof zone?.duty === "number" ? zone.duty : null;
    const hottest = zone?.hottest;
    const over = hottest && typeof hottest.value === "number" && typeof hottest.limit === "number"
      && hottest.value >= hottest.limit;
    let detail = typeof zone?.reason === "string" ? zone.reason : "No reading yet";
    if (typeof zone?.written === "number") {
      detail += ` Last duty command sent: ${zone.written} % (acknowledged write, not measured duty`
        + `${closedLoop ? "" : "; closed-loop control is not currently evidenced"}).`;
    }
    return {
      label: typeof zone?.label === "string" ? zone.label : `Zone ${zone?.zone}`,
      value: duty === null ? "—" : `${verb}${duty} %`,
      duty,
      detail,
      tone: duty === null ? "unknown" : over || duty === 100 ? "warn"
        : state.mode === "auto" && !closedLoop ? "unknown" : "ok",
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
    return result;
  }
  if (!state?.control_enabled) {
    result.auto = { enabled: false, reason: "Set FAN_CONTROL=1 in /etc/kvm/bmc.conf on the hub to allow this." };
  } else if (state?.control_suppressed === true || state?.restore_pending === true || state?.ownership_blocked === true) {
    const cause = state.control_suppressed_reason || "Fan ownership is uncertain";
    result.auto = {
      enabled: false,
      reason: cause + (/[.!?]$/.test(cause) ? "" : ";")
        + " Automatic control is suppressed until matching evidence arrives.",
    };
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
  if (code === "fan_restore_unconfirmed") {
    return "The previous fan hand-back has not been confirmed. The hub will not take control until a matching mode readback arrives.";
  }
  if (code === "fan_ownership_uncertain") {
    return "The fan ownership record does not match this sidecar target. Automatic control is suppressed; check the original BMC directly.";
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
  const evidenceList = document.getElementById("fan-evidence");
  const warningsList = document.getElementById("fan-warnings");
  const decisionsList = document.getElementById("fan-decisions");
  const profile = document.getElementById("fan-profile");
  const buttons = [...document.querySelectorAll("[data-fan-mode]")];
  if (!container || !summary || !zonesList || !buttons.length) return;

  let state = null;
  let role = null;
  let busy = false;
  let message = null;
  let fanLabels = {};
  let labelsLoaded = false;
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
    const headline = message || fanSummary(state, fanLabels);
    summary.textContent = headline.text;
    summary.dataset.tone = headline.tone;
    const available = fanModeAvailability(state, role);
    // A verification flip after startup means the server would reject every write here:
    // the controls must look as dead as they are, not only fail after confirmation.
    const verificationGone = typeof window !== "undefined" && window.kvmBmcVerified === false;
    const staleReason = "Machine verification changed since this page loaded — reload for the current machine.";
    for (const button of buttons) {
      const mode = button.dataset.fanMode;
      button.setAttribute("aria-pressed", String(state.mode === mode));
      button.disabled = busy || verificationGone || !available[mode]?.enabled;
      button.title = verificationGone ? staleReason : available[mode]?.reason || "";
    }
    if (profile) {
      profile.value = state.profile || "balanced";
      profile.disabled = busy || verificationGone || role === "viewer";
      if (verificationGone) profile.title = staleReason;
    }
    if (note) {
      const reason = state.mode !== "auto" && available.auto.reason ? ` ${available.auto.reason}` : "";
      note.textContent = `${FAN_MODES[state.mode]?.note || ""}${reason} Lowest duty: ${state.min_duty ?? "?"} %.`;
    }
    if (evidenceList) {
      evidenceList.replaceChildren();
      for (const row of fanEvidenceRows(state)) {
        const node = item(evidenceList, "fan-evidence-label", row.label, row.tone);
        const value = document.createElement("span");
        value.className = "fan-evidence-value";
        value.textContent = row.value;
        const detail = document.createElement("span");
        detail.className = "fan-evidence-detail";
        detail.textContent = row.detail;
        node.append(value, detail);
      }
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
        const node = item(warningsList, "record-title", formatFanWarningText(warning, fanLabels), "warn");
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
      if (evidenceList) evidenceList.replaceChildren();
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
    // Startup capabilities can be stale when verification flips while this panel is open:
    // console_status republishes the live flag, and a false here means the server would
    // reject the write — refuse honestly instead of offering it.
    if (typeof window !== "undefined" && window.kvmBmcVerified === false) {
      busy = false;
      message = { text: "Machine verification changed since this page loaded — the BMC would reject this. Reload the page for the current machine.", tone: "fault" };
      render();
      setTimeout(() => { message = null; render(); }, 8000);
      return;
    }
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

  async function loadFanLabels() {
    if (labelsLoaded) return;
    labelsLoaded = true;
    try {
      const payload = await getJson("/hub/api/fan-labels?server=%40bmc");
      if (payload && typeof payload === "object" && payload.labels && typeof payload.labels === "object") {
        fanLabels = payload.labels;
        render();
      }
    } catch (error) {
      // Labels are optional display metadata; keep fan control working without them.
    }
  }

  document.addEventListener("bmc:fan-labels", (event) => {
    if (event.detail?.server !== "@bmc" || !event.detail?.labels || typeof event.detail.labels !== "object") return;
    fanLabels = event.detail.labels;
    labelsLoaded = true;
    render();
  });

  refresh();
  loadFanLabels();
  // The fan block sits in the BMC tab: poll only while that tab is on screen, and refresh at once
  // when it is opened again.
  if (poll) {
    poll.every(5000, refresh, { when: () => poll.panelShown("monitoring"), wakeOn: ["console:tab", "rack:view"] });
  } else {
    setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  }
});
