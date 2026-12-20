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
      state.observation?.input?.ready === true;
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

// Normalize the input evidence table emitted by newer hubs. Missing or null
// tri-state values stay null: unknown is not false. Older hubs do not have the
// table at all, so callers keep their legacy fallback wording in that case.
function consoleInputEvidence(input) {
  const evidence = input?.evidence && typeof input.evidence === "object" ? input.evidence : {};
  const binding = evidence.configured_binding && typeof evidence.configured_binding === "object"
    ? evidence.configured_binding : {};
  const host = evidence.host_attachment && typeof evidence.host_attachment === "object"
    ? evidence.host_attachment : {};
  const local = evidence.local_transport && typeof evidence.local_transport === "object"
    ? evidence.local_transport : {};
  const target = evidence.target_effect && typeof evidence.target_effect === "object"
    ? evidence.target_effect : {};
  return {
    present: input?.evidence !== undefined,
    transport: evidence.transport || input?.transport || "unknown",
    binding: binding.state || "unknown",
    controllerAvailable: typeof binding.controller_available === "boolean" ? binding.controller_available : null,
    hostState: host.state || "unknown",
    hostAttached: typeof host.attached === "boolean" ? host.attached : null,
    hostConfigured: typeof host.configured === "boolean" ? host.configured : null,
    hostSuspended: typeof host.suspended === "boolean" ? host.suspended : null,
    localOpen: typeof local.open === "boolean" ? local.open : null,
    transportReady: typeof evidence.transport_ready === "boolean" ? evidence.transport_ready : null,
    emulatorReport: evidence.last_valid_emulator_report !== undefined
      ? evidence.last_valid_emulator_report : input?.emulator ?? null,
    targetEffect: target.keystroke || "unobserved",
  };
}

// The first missing layer in a gadget input chain. This is deliberately not a
// target-side diagnosis: even the best case says only that the transport can
// carry reports, never that the target's firmware or OS accepted one.
function consoleInputProblem(input) {
  const evidence = consoleInputEvidence(input);
  if (input?.transport === "uart") {
    return CONSOLE_INPUT_EMULATOR_PROBLEMS[input.state] || CONSOLE_INPUT_EMULATOR_PROBLEMS.closed;
  }
  if (evidence.controllerAvailable === false || evidence.hostState === "unavailable") {
    return "No USB device controller is available on the hub for keyboard and mouse output.";
  }
  if (evidence.binding === "unconfigured") return "The USB keyboard and mouse gadget is not configured on the hub.";
  if (evidence.binding === "unbound") return "The USB keyboard and mouse gadget is not bound to a device controller.";
  if (evidence.localOpen === false) return "The hub's keyboard and mouse gadget endpoints are not open.";
  if (evidence.hostState === "not attached") {
    return "The bound USB gadget reports no attached host; this does not prove that the cable is absent.";
  }
  if (evidence.hostSuspended === true) {
    return "The USB host has suspended the gadget, so input reports cannot flow now.";
  }
  if (evidence.hostConfigured === false) {
    return "The attached USB host has not configured the keyboard and mouse gadget.";
  }
  if (evidence.transportReady === null) return "The USB host state is unknown, so input readiness is unproven.";
  return "The USB gadget input transport is not ready.";
}

function consoleInputEffectFragment(input) {
  return consoleInputEvidence(input).targetEffect === "observed"
    ? "target input effect separately attested"
    : "no target input effect attested";
}

// Positive readiness only: null/unknown evidence is not ready, but it is not
// rewritten into a measured hardware failure either.
function consoleInputTransportReady(input) {
  if (input?.evidence !== undefined) return consoleInputEvidence(input).transportReady === true;
  return input?.ready === true;
}

function consoleInputNeedsAttention(input) {
  if (input?.evidence !== undefined) return !consoleInputTransportReady(input);
  return input?.ready === false;
}

function consoleInputAlertTitle(input) {
  if (input?.evidence !== undefined && consoleInputEvidence(input).transportReady === null) {
    return "Keyboard and mouse output readiness unproven";
  }
  return "Keyboard and mouse output unavailable";
}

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
    // The capture mode decides what missing frames mean: only local mode may read the local
    // device probe as evidence, and a remote pipeline with no frames is a pipeline problem,
    // never a missing camera.
    const capture = captureEligibility(video, hardware);
    add("video_stale", "warn", "No fresh video from the target",
        capture.state === "unavailable" ? capture.detail + "."
          : power === "on" ? "The target reports power on but frames are not arriving."
          : "Frames are not arriving and the power state is unknown.");
  }
  const input = state.observation?.input;
  if (!state.bmcVideoSource && input && consoleInputNeedsAttention(input)) {
    add("input_unavailable", "warn", consoleInputAlertTitle(input),
        input.transport === "uart"
          ? CONSOLE_INPUT_EMULATOR_PROBLEMS[input.state] || CONSOLE_INPUT_EMULATOR_PROBLEMS.closed
          : input.evidence ? consoleInputProblem(input)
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

// Whether the hub monitor is running, whether collection works, and how much is
// known about notification delivery. Collection, destination configuration,
// delivery attempts and endpoint acceptance are separate facts: none of them
// proves that a person received a notification.
function monitorFinite(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function monitorAgeS(timed, nowMs) {
  if (!timed || typeof timed !== "object") return null;
  if (monitorFinite(timed.age_s) && timed.age_s >= 0) return timed.age_s;
  if (monitorFinite(timed.at_unix_ms)) return (nowMs - timed.at_unix_ms) / 1000;
  if (typeof timed.at === "string") {
    const parsed = Date.parse(timed.at);
    if (monitorFinite(parsed)) return (nowMs - parsed) / 1000;
  }
  return null;
}

function monitorFormatAge(ageS) {
  if (!monitorFinite(ageS)) return "at an unknown time";
  if (ageS < 0) return "at a future time";
  const age = ageS;
  if (age < 60) return `${Math.round(age)} s ago`;
  if (age < 90 * 60) return `${Math.round(age / 60)} min ago`;
  return `${Math.round(age / 3600)} h ago`;
}

// Never echo a channel string from the state file. A malformed or old file may
// contain an endpoint URL; the UI needs only the type of destination.
function monitorChannelLabels(channels) {
  const labels = [];
  for (const channel of Array.isArray(channels) ? channels : []) {
    let label = "configured channel";
    if (channel === "email") label = "email";
    else if (channel === "webhook") label = "webhook";
    else if (typeof channel === "string") {
      const match = channel.match(/^webhook:(json|slack|discord|ntfy)$/);
      if (match) label = match[1] === "json" ? "webhook" : match[1];
    }
    if (!labels.includes(label)) labels.push(label);
  }
  return labels;
}

function monitorResultChannelLabel(name) {
  if (name === "webhook") return "webhook";
  if (name === "email") return "email";
  if (name === "send") return "delivery";
  return "configured channel";
}

function monitorFailedChannels(results, channels) {
  const labels = [];
  const valid = results && typeof results === "object" && !Array.isArray(results);
  for (const [name, result] of valid ? Object.entries(results) : []) {
    if (result === "ok") continue;
    const label = monitorResultChannelLabel(name);
    if (!labels.includes(label)) labels.push(label);
  }
  for (const key of monitorExpectedResultChannels(channels)) {
    if (valid && Object.prototype.hasOwnProperty.call(results, key)) continue;
    const label = monitorResultChannelLabel(key);
    if (!labels.includes(label)) labels.push(label);
  }
  return labels;
}

function monitorFailureClasses(results, channels) {
  const classes = [];
  const add = (name) => {
    if (!classes.includes(name)) classes.push(name);
  };
  const valid = results && typeof results === "object" && !Array.isArray(results);
  for (const [, result] of valid ? Object.entries(results) : []) {
    if (result === "ok") continue;
    const match = typeof result === "string" ? result.match(/^failed:\s*([A-Za-z][A-Za-z0-9_]{0,63})$/) : null;
    add(match ? match[1] : "DeliveryError");
  }
  for (const key of monitorExpectedResultChannels(channels)) {
    if (!valid || !Object.prototype.hasOwnProperty.call(results, key)) add("NoResult");
  }
  return classes;
}

function monitorRecord(value) {
  return value && typeof value === "object" && !Array.isArray(value) ? value : null;
}

function monitorExpectedResultChannels(channels) {
  const expected = [];
  for (const channel of Array.isArray(channels) ? channels : []) {
    const webhook = typeof channel === "string" &&
      (channel === "webhook" || /^webhook:(json|slack|discord|ntfy)$/.test(channel));
    const key = channel === "email" ? "email" : webhook ? "webhook" : null;
    if (key && !expected.includes(key)) expected.push(key);
  }
  return expected;
}

function monitorAttemptOutcome(attempt, channels) {
  if (!monitorRecord(attempt)) return "none";
  const results = attempt.results;
  if (!results || typeof results !== "object" || Array.isArray(results)) return attempt.ok === false ? "failed" : "unknown";
  const entries = Object.entries(results);
  if (!entries.length) return attempt.ok === false ? "failed" : "unknown";
  const missing = monitorExpectedResultChannels(channels)
    .some((key) => !Object.prototype.hasOwnProperty.call(results, key));
  if (missing || attempt.ok === false) return "failed";
  return entries.every(([, result]) => result === "ok") ? "ok" : "failed";
}

function monitorBatchText(count) {
  return `${count} notification batch${count === 1 ? "" : "es"}`;
}

function consoleMonitorStatus(alertsState, nowMs) {
  const incomplete = {
    running: false,
    enabled: alertsState && typeof alertsState === "object" && alertsState.enabled === false ? false : null,
    stale: false,
    collection: "unknown",
    destination: "unknown",
    delivery: "unknown",
    tone: "warn",
    label: "Not running",
    detail: "Problems are only seen while someone has this console open.",
  };
  if (!alertsState || typeof alertsState !== "object" || !monitorFinite(alertsState.updated_at_unix_ms)) {
    return incomplete;
  }

  const poll = monitorFinite(alertsState.poll_s) && alertsState.poll_s > 0
    ? Math.min(Math.max(alertsState.poll_s, 5), 3600) : 15;
  const ageS = (nowMs - alertsState.updated_at_unix_ms) / 1000;
  const stale = ageS > poll * 3 + 30 || ageS < -30;
  const deliveryState = alertsState.delivery && typeof alertsState.delivery === "object" && !Array.isArray(alertsState.delivery)
    ? alertsState.delivery : {};
  const rawChannels = Array.isArray(deliveryState.channels) ? deliveryState.channels : alertsState.channels;
  const channelLabels = monitorChannelLabels(rawChannels);
  const configured = channelLabels.length > 0 && deliveryState.configured !== false;
  const hasDeliveryKey = (key) => Object.prototype.hasOwnProperty.call(deliveryState, key);
  const legacyAttempt = monitorRecord(alertsState.last_delivery);
  const lastAttempt = hasDeliveryKey("last_attempt") ? monitorRecord(deliveryState.last_attempt) : legacyAttempt;
  const attemptOutcome = monitorAttemptOutcome(lastAttempt, rawChannels);
  // Explicit nulls are evidence that there is no such record. Only a missing
  // nested field (an old version-1 payload) falls back to the legacy record.
  const recordedSuccess = hasDeliveryKey("last_success") ? monitorRecord(deliveryState.last_success)
    : attemptOutcome === "ok" ? lastAttempt : null;
  // A success record must itself account for every configured standard channel;
  // otherwise it is history shaped like success, not delivery evidence.
  const lastSuccess = recordedSuccess && monitorAttemptOutcome(recordedSuccess, rawChannels) === "ok" ? recordedSuccess : null;
  const lastFailure = hasDeliveryKey("last_failure") ? monitorRecord(deliveryState.last_failure)
    : attemptOutcome === "failed" ? lastAttempt : null;
  const undelivered = monitorFinite(deliveryState.undelivered_batches)
    ? deliveryState.undelivered_batches
    : monitorFinite(alertsState.undelivered_batches) ? alertsState.undelivered_batches : 0;
  const exhausted = monitorFinite(deliveryState.retry_exhausted_batches) ? deliveryState.retry_exhausted_batches : 0;
  const lastRetryExhausted = monitorRecord(deliveryState.last_retry_exhausted);
  const collection = alertsState.last_check_ok === true ? "ok" : alertsState.last_check_ok === false ? "failing" : "unknown";

  let delivery = "unknown";
  if (!configured) delivery = "unconfigured";
  else if (attemptOutcome === "failed") delivery = "failing";
  else if (lastSuccess) delivery = lastFailure && attemptOutcome === "ok" ? "recovered" : "accepted";
  else if (attemptOutcome === "none" || attemptOutcome === "unknown") delivery = "unproven";

  const base = {
    running: alertsState.running === true,
    enabled: alertsState.enabled === false ? false : alertsState.enabled === true ? true : null,
    stale,
    collection,
    destination: configured ? "configured" : "unset",
    delivery,
    undeliveredBatches: undelivered,
    retryExhaustedBatches: exhausted,
    externalReceipt: "unconfirmed",
  };

  if (alertsState.enabled === false) {
    let detail = "The monitor is disabled in its configuration. It is not polling and no notification destination is active.";
    if (stale) {
      const when = ageS < -30 ? "has a future timestamp" : `was written ${monitorFormatAge(ageS)}`;
      detail += ` This disabled record ${when}; if the configuration changed, the current daemon state is unknown.`;
    }
    return { ...base, running: false, tone: "unknown", label: "Disabled", detail };
  }
  if (alertsState.running !== true) return { ...base, ...incomplete, enabled: base.enabled };
  if (stale) {
    const when = ageS < -30 ? "has a future timestamp" : `was written ${monitorFormatAge(ageS)}`;
    return { ...base, running: false, tone: "warn", label: "Stopped",
             detail: `The monitor state ${when}. An old healthy state file does not prove the daemon is still running or that any notification was received.` };
  }

  const details = [];
  const pollAge = monitorAgeS(alertsState.last_successful_poll, nowMs);
  if (collection === "failing") {
    details.push(`The latest poll failed; last successful poll ${monitorFormatAge(pollAge)}.`);
  } else if (collection === "ok") {
    details.push(`Last successful poll ${monitorFormatAge(pollAge)}.`);
  } else {
    details.push("Poll success is unknown.");
  }
  if (channelLabels.length) {
    details.push(`Notifies via ${channelLabels.join(", ")}; checks every ${poll} s.`);
  }

  const attemptAge = monitorAgeS(lastAttempt, nowMs);
  const successAge = monitorAgeS(lastSuccess, nowMs);
  const failureAge = monitorAgeS(lastFailure, nowMs);
  const exhaustedAge = monitorAgeS(lastRetryExhausted, nowMs);
  const exhaustedText = `${monitorBatchText(exhausted)} dropped after retry exhaustion` +
    `${lastRetryExhausted ? `; latest drop ${monitorFormatAge(exhaustedAge)}` : ""}`;
  if (delivery === "failing") {
    const failed = monitorFailedChannels(lastAttempt?.results, rawChannels);
    const classes = monitorFailureClasses(lastAttempt?.results, rawChannels);
    const reason = classes.length ? ` (${classes.join(", ")})` : "";
    details.push(`The most recent delivery attempt failed${failed.length ? ` for ${failed.join(", ")}` : ""} ${monitorFormatAge(attemptAge)}${reason}.`);
    details.push(lastSuccess ? `Last channel acceptance ${monitorFormatAge(successAge)}.`
                             : "No notification batch has been accepted yet.");
    if (exhausted > 0) details.push(`${exhaustedText}.`);
  } else if (delivery === "unproven" && configured) {
    details.push("No notification batch has been accepted yet. Healthy polling only proves collection and cannot confirm the destination or external receipt.");
  } else if ((delivery === "accepted" || delivery === "recovered") && lastSuccess) {
    details.push(`${delivery === "recovered" ? "Delivery recovered; last" : "Last"} channel acceptance ${monitorFormatAge(successAge)}.`);
    if (delivery === "recovered" && lastFailure) details.push(`Last delivery failure ${monitorFormatAge(failureAge)}.`);
    if (exhausted > 0) details.push(`${exhaustedText} before recovery.`);
  }
  if (undelivered > 0) details.push(`${monitorBatchText(undelivered)} waiting for retry.`);

  let label = "Watching";
  let tone = "unknown";
  const checksFailing = collection === "failing";
  const deliveryFailing = delivery === "failing";
  if (checksFailing && deliveryFailing) {
    label = "Checks and notifications failing";
    tone = "fault";
  } else if (checksFailing) {
    label = "Checks failing";
    tone = "fault";
  } else if (deliveryFailing) {
    label = "Notifications failing";
    tone = "fault";
  } else if (!configured) {
    label = "Watching, no destination";
    tone = "warn";
    details.push("No webhook or email destination is configured, so alerts are recorded locally but cannot be sent.");
  } else if (delivery === "unproven") {
    label = "Watching, delivery unproven";
    tone = "unknown";
  } else if (undelivered > 0 && (delivery === "accepted" || delivery === "recovered")) {
    label = "Watching, retrying notifications";
    tone = "warn";
  } else if (exhausted > 0) {
    label = "Watching, delivery recovered";
    tone = "warn";
  } else if (delivery === "accepted" || delivery === "recovered") {
    label = "Watching";
    tone = "ok";
  }

  if (configured) {
    details.push("Channel acceptance means only that the webhook or mail server accepted the message; external receipt is unconfirmed.");
  }
  return { ...base, running: true, tone, label, detail: details.join(" ") };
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
                    hubStorage: null, recovery: null,
                    bmc: undefined, bmcSensors: null, inventory: null, lastAudit: null, me: null, updatedAt: null,
                    consoleTarget: null, triagePreviewRequestTarget: null,
                    identityGeneration: 0, identityRefresh: 0 };
    let previewLoadedAt = 0;
    let previewRequestSerial = 0;
    const CONSOLE_SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;

    function selectedConsoleServer() {
      if (typeof location === "undefined") return null;
      const match = /^#console=(.*)$/.exec(location.hash || "");
      if (!match) return null;
      let name = null;
      try { name = decodeURIComponent(match[1]); } catch { name = null; }
      return name && CONSOLE_SERVER_NAME.test(name) ? name : null;
    }
    let meRequestSerial = 0;
    let meAnsweredSerial = 0;
    let identityKey = null;

    // poll.js: shared timing (hidden-tab pause, performance mode) and one shared answer for the
    // documents several modules read at load. Absent (unit tests), plain timers and fetches.
    const poll = typeof kvmPoll !== "undefined" ? kvmPoll : null;
    const SHARED = new Set(["/api/capabilities", "/hub/api/fleet"]);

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

    // Identity answers can overlap when a slow timer fires while an earlier read is still open.
    // Only the newest completed answer may publish; an older admin answer must not re-enable
    // controls after a newer answer has already reported demotion.
    function noteIdentity(me) {
      const user = typeof me?.user === "string" ? me.user : "";
      const role = typeof me?.role === "string" ? me.role : "";
      const key = `${user}\0${role}`;
      if (key === identityKey) return;
      identityKey = key;
      state.identityGeneration += 1;
    }

    async function loadIdentity() {
      const serial = ++meRequestSerial;
      try {
        const me = await getJson("/api/auth/me");
        if (serial < meAnsweredSerial) return true;  // stale: a newer answer already won
        meAnsweredSerial = serial;
        state.me = me;
        state.identityRefresh += 1;
        delete state.failed.me;
        noteIdentity(me);
        return true;
      } catch (error) {
        if (serial >= meAnsweredSerial) {
          meAnsweredSerial = serial;
          state.me = null;
          state.failed.me = true;
          noteIdentity(null);
        }
        return false;
      }
    }

    // state.failed names the reads whose last attempt failed (their value is then null), so a view
    // can tell "not loaded yet" from "the hub did not answer".
    state.failed = {};
    async function loadPreview() {
      const target = selectedConsoleServer();
      const serial = ++previewRequestSerial;
      const path = "/hub/api/agent/playbook/preview" + (target ? `?server=${encodeURIComponent(target)}` : "");
      try {
        const preview = await getJson(path);
        if (serial !== previewRequestSerial || target !== selectedConsoleServer()) return false;
        state.triagePreview = preview;
        state.triagePreviewRequestTarget = target;
        delete state.failed.triagePreview;
        previewLoadedAt = Date.now();
        return true;
      } catch (error) {
        if (serial === previewRequestSerial) {
          state.triagePreview = null;
          state.failed.triagePreview = true;
          previewLoadedAt = Date.now();
        }
        return false;
      }
    }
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

    // Panels that read capabilities once at startup (bmc_monitoring, fan_control) cannot
    // reconfigure themselves when verification flips. A forced reload would collide with
    // unsaved-edit protection elsewhere on the page, so the flip surfaces as a banner with
    // an explicit reload action instead — the operator chooses when nothing is at stake.
    // Meanwhile every startup panel republishes the live flag on window, and write paths
    // (fan_control) refuse once the flag reads false, so no dead write is ever offered.
    // A null (unknown/failed) answer is never a flip; the first answer only initializes.
    let establishedBmcFlag;
    let flipBanner = null;
    function bannerOnCapabilityFlip() {
      if (!state.capabilities) return;
      const current = state.capabilities.bmc === true;
      if (typeof window !== "undefined") window.kvmBmcVerified = current;
      if (establishedBmcFlag === undefined) {
        establishedBmcFlag = current;
        return;
      }
      if (current === establishedBmcFlag || typeof document.createElement !== "function") return;
      if (flipBanner) return;
      const banner = document.createElement("div");
      banner.id = "capability-flip-banner";
      banner.className = "capability-flip-banner";
      const text = document.createElement("span");
      text.textContent = "Machine verification changed. Fan and monitoring panels on this page are out of date.";
      const reload = document.createElement("button");
      reload.type = "button";
      reload.textContent = "Reload for the current machine";
      reload.addEventListener("click", () => {
        if (typeof location !== "undefined" && location.reload) location.reload();
      });
      const dismiss = document.createElement("button");
      dismiss.type = "button";
      dismiss.textContent = "Dismiss";
      dismiss.addEventListener("click", () => {
        if (banner.remove) banner.remove();
        else banner.hidden = true;
        flipBanner = null;
        // Dismissal acknowledges this flip: without it the next status poll would recreate the
        // banner while verification still differs from page load. A further flip re-shows it.
        establishedBmcFlag = current;
      });
      banner.appendChild(text);
      banner.appendChild(reload);
      banner.appendChild(dismiss);
      if (document.body && document.body.appendChild) document.body.appendChild(banner);
      flipBanner = banner;
    }

    function publish() {
      state.consoleTarget = selectedConsoleServer();
      if (state.triagePreview && state.triagePreviewRequestTarget !== state.consoleTarget) state.triagePreview = null;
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
      bannerOnCapabilityFlip();
      document.dispatchEvent(new CustomEvent("console:status", { detail: state }));
    }
    document.addEventListener("bmc:source", publish);
    if (typeof window !== "undefined") {
      window.addEventListener("hashchange", () => {
        const next = selectedConsoleServer();
        if (next === state.consoleTarget) return;
        state.consoleTarget = next;
        previewRequestSerial += 1;
        state.triagePreview = null;
        state.triagePreviewRequestTarget = null;
        delete state.failed.triagePreview;
        previewLoadedAt = 0;
        publish();
        refreshSlow();
      });
    }

    async function refreshFast() {
      const ok = await load("observation", "/api/agent/observation");
      publish();
      return ok;  // false: the poller backs off while the hub does not answer
    }

    // Capability replies are generation-tracked: a slow older reply resolving after a newer
    // one must not re-enable controls the newer answer just turned off (UI04).
    let capabilitiesGeneration = 0;
    async function refreshCapabilities() {
      const generation = ++capabilitiesGeneration;
      try {
        const reply = await getJson("/api/capabilities");
        if (generation !== capabilitiesGeneration) return false;  // stale: a newer read owns the state
        state.capabilities = reply;
        delete state.failed.capabilities;
        return true;
      } catch (error) {
        if (generation !== capabilitiesGeneration) return false;
        state.capabilities = null;
        state.failed.capabilities = true;
        return false;
      }
    }

    async function refreshSlow() {
      // Capabilities are recomputed by the hub on each request and re-read here every slow
      // cycle: a profile or settings change must reach the panels without a page reload.
      await refreshCapabilities();
      if (state.capabilities?.bmc !== true) {
        // The flag flipped off (or is unknown): any earlier BMC health is configuration history,
        // not evidence, and must not keep power routing or reachability alive.
        state.bmc = undefined;
        state.bmcSensors = null;
      }
      const jobs = [
        loadIdentity(),
        load("netboot", "/api/netboot"),
        load("netdisk", "/api/netdisk/status"),
        load("inventory", "/api/inventory"),
        load("fleet", "/hub/api/fleet"),
        load("recovery", "/hub/api/agent/recovery"),
        load("hubStorage", "/api/device/storage"),
        load("alerts", "/api/alerts"),
        getJson("/api/audit?limit=1").then((entries) => {
          state.lastAudit = Array.isArray(entries) && entries.length ? entries[entries.length - 1] : null;
        }).catch(() => { state.lastAudit = null; }),
      ];
      if (Date.now() - previewLoadedAt >= 60000) {
        jobs.push(loadPreview());
      }
      if (state.capabilities?.bmc === true) {
        jobs.push(load("bmc", "/api/bmc/health"), load("bmcSensors", "/api/bmc/sensors"));
      }
      await Promise.all(jobs);
      publish();
    }

    // Other views ask for an immediate refresh after they change something; a settings save
    // or USB profile switch flips capability flags, so the re-read happens here, not on reload.
    document.addEventListener("console:refresh", () => {
      previewLoadedAt = 0;
      refreshFast();
      refreshSlow();
    });
    // Returning to the tab (or restoring it from the browser's page cache) re-reads too:
    // another tab may have changed the profile while this one was away.
    if (typeof window !== "undefined" && window && typeof window.addEventListener === "function") {
      window.addEventListener("pageshow", (event) => { if (event.persisted) refreshSlow(); });
    }
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSlow(); });

    (async () => {
      await load("capabilities", "/api/capabilities");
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
