// Overview: one row per subsystem, built from the shared console status.
// Every row states what was observed and where it came from; nothing here
// infers hardware health beyond what the endpoints report.

// Older hubs only report the original NFS rescue checks.
function rescueStatus(netdisk) {
  const rescue = netdisk?.rescue || netdisk?.nfs;
  if (!rescue) return null;
  const backend = rescue.backend || "nfs";
  const label = backend === "iscsi" ? "iSCSI configuration" : backend === "nfs" ? "NFS export" : "Storage type";
  const next = {
    metadata: "Check the rescue bundle’s meta.json for invalid or conflicting storage settings",
    bundle: "Deploy the complete rescue bundle including its overlay",
    nfs_export: "Check the NFS export configuration",
    initiator_package: rescue.initiatorPackage === "missing" ? "The bundle is missing the open-iscsi package"
      : "No open-iscsi package evidence in the bundle manifest",
    configuration: "Check iSCSI configuration, tools and allowed initiator",
    backing: "Check the dedicated backing volume and its mount identity",
    inventory: "The hub could not read the iSCSI inventory",
    service: "The iSCSI service did not answer",
    portal: "Check that the only portal matches the current boot address",
    lun: "Check the bundle’s target IQN, LUN 1 and backing file",
    initiator: "Check the single allowed client against the rescue target",
    session: "Waiting for one matching rescue session on LUN 1",
    target_mount: "Confirm the work mount on the booted target",
  };
  const kind = rescue.metadata === "legacy" ? "Legacy NFS (no manifest)"
    : rescue.metadata === "missing" ? "No manifest" : backend === "iscsi" ? "iSCSI"
    : backend === "nfs" ? "NFS" : "Invalid manifest";
  const pending = next[rescue.prerequisite] || (backend === "iscsi" ? "Check the iSCSI service and dedicated LUN"
    : backend === "nfs" ? "Check the NFS export" : next.metadata);
  const configured = rescue.storageConfigured ?? rescue.exportConfigured;
  // Older servers only know that the service is configured.
  const status = backend === "iscsi" && rescue.status === "ready_for_validation" && rescue.sessionConfirmed !== true
    ? "incomplete" : rescue.status;
  return { ...rescue, backend, label, kind, pending, configured, status };
}

// The lock keys the target has switched on, from the emulator's keyboard LEDs.
function overviewLockKeys(leds) {
  const on = [["num_lock", "Num"], ["caps_lock", "Caps"], ["scroll_lock", "Scroll"]]
    .filter(([key]) => leds?.[key] === true).map(([, name]) => name);
  return on.length ? `${on.join(", ")} Lock on` : "no lock keys on";
}

// The input emulator as its last status frame describes it (docs/HID-LINK.md).
function overviewInputEmulator(input) {
  const emulator = input.emulator;
  const name = emulator?.firmware ? `Input emulator ${emulator.firmware}` : "Input emulator";
  const age = typeof emulator?.status_age_s === "number" ? emulator.status_age_s : null;
  const evidenced = input.evidence !== undefined;
  let detail;
  switch (input.state) {
    case "ready":
      detail = evidenced
        ? `${name} reports USB enumeration and hub contact · ${overviewLockKeys(emulator?.leds)}`
        : `${name} enumerated by the target · ${overviewLockKeys(emulator?.leds)}`;
      break;
    case "no_status":
      detail = "Serial link open, but the emulator sends no status (firmware 1.0, unpowered or its TX not wired)";
      break;
    case "stale":
      detail = `${name} stopped reporting${age === null ? "" : ` ${Math.round(age)} s ago`}`;
      break;
    case "not_enumerated":
      detail = `${name} is running; the target has not enumerated its keyboard and mouse`;
      break;
    case "not_receiving":
      detail = `${name} does not receive the hub's frames (hub TX to GP1)`;
      break;
    default:  // a hub from before the status channel reports only whether its port opened
      detail = `Input emulator over serial${input.ready ? "; its USB side is not reported" : " could not be opened"}`;
  }
  return evidenced ? `${detail} · ${consoleInputEffectFragment(input)}` : detail;
}

function overviewRows(state) {
  const rows = [];
  const path = consoleControlPath(state);
  rows.push({ id: "path", label: "Managed via", tone: path.tone, value: path.label,
              detail: state.bmcVideoSource ? "Power and health use IPMI; remote video and input use BMC iKVM." : path.detail,
              tab: path.id === "fleet" || path.id === "bmc" || path.id === "fallback" ? "monitoring" : undefined });
  const power = consolePower(state);
  const powerState = power?.state;
  const running = state.observation?.action_in_progress;
  rows.push({
    id: "power", label: "Power", tab: "control",
    tone: powerState === "on" ? "ok" : "unknown",
    value: powerState === "on" ? "On" : powerState === "off" ? "Off" : "Unknown",
    detail: typeof running === "string" && running
      ? `${running.charAt(0).toUpperCase()}${running.slice(1)} in progress`
      : !power ? "Power state unavailable"
      : power.source === "ipmi" ? "Read from the configured IPMI BMC"
      : power.source === "none" || powerState === "unknown" ? "Power LED sense is not configured or unreadable"
      : `Source: ${power.source}`,
  });

  const video = state.observation?.video_health;
  const hardware = state.observation?.hardware;
  const age = typeof video?.last_frame_age_s === "number" ? video.last_frame_age_s : null;
  rows.push({
    id: "video", label: "Video",
    tone: state.bmcVideoSource ? "unknown" : !video ? "unknown" : video.ok ? "ok" : "warn",
    value: state.bmcVideoSource ? "BMC iKVM" : !video ? "Unknown" : video.ok ? "Frames arriving" : age === null ? "No frame observed" : "Stale",
    detail: state.bmcVideoSource ? "BMC transport available; a visible target frame is not confirmed."
      : !video ? "Video health unavailable"
      : age === null ? (typeof captureEligibility === "function" && captureEligibility(video, hardware).state === "unavailable"
        ? captureEligibility(video, hardware).detail
        : "The capture pipeline has not written a frame")
      : `Last frame ${age < 120 ? `${age.toFixed(1)} s` : `${Math.round(age / 60)} min`} ago`,
  });

  const input = state.observation?.input;
  const inputEvidence = input?.evidence !== undefined ? consoleInputEvidence(input) : null;
  let inputTone = state.bmcVideoSource ? "unknown" : !input ? "unknown" : input.ready ? "ok" : "warn";
  let inputValue = state.bmcVideoSource ? (state.bmcVideoViewOnly ? "View only" : "BMC iKVM")
    : !input ? "Unknown" : input.ready ? "Ready" : "Unavailable";
  let inputDetail = state.bmcVideoSource ? (state.bmcVideoViewOnly
    ? "This server is view only (access = read): its keyboard and mouse are not sent."
    : "Keyboard and mouse are sent through the BMC session.")
    : !input ? "Input status unavailable"
    : input.transport === "uart" ? overviewInputEmulator(input)
      : input.ready ? "USB gadget on the hub is open"
      : hardware?.usb_udc_state === "not attached" ? "USB device link is not attached to a target"
      : `USB gadget on the hub is not open (controller: ${hardware?.usb_udc_state || "unknown"})`;
  if (!state.bmcVideoSource && inputEvidence) {
    const transportReady = inputEvidence.transportReady === true;
    inputValue = transportReady ? "Transport ready" : inputEvidence.transportReady === null ? "Unproven" : "Unavailable";
    inputTone = transportReady ? "ok" : inputEvidence.transportReady === null ? "unknown" : "warn";
    inputDetail = input.transport === "uart" ? overviewInputEmulator(input)
      : transportReady ? `USB gadget is bound and the host has configured it · ${consoleInputEffectFragment(input)}`
      : `${consoleInputProblem(input)} No target input effect is attested.`;
  }
  rows.push({ id: "input", label: "Input", tab: "control", tone: inputTone, value: inputValue, detail: inputDetail });

  const netboot = state.netboot;
  const current = netboot?.current;
  const currentName = typeof current === "string" ? current
    : current && typeof current === "object" ? (current.name || current.id || null) : null;
  // A catalog kvm-web could not load lists no images, but PXE clients still get the previous menu.
  const catalogUnloaded = netboot?.catalogStatus === "degraded";
  rows.push({
    id: "netboot", label: "Next boot", tab: "boot",
    tone: !netboot ? "unknown" : catalogUnloaded || netboot.controlStatus === "failed" ? "fault" : netboot.enabled ? "ok" : "unknown",
    value: !netboot ? "Unknown" : catalogUnloaded ? "Boot catalog not loaded"
      : !netboot.enabled ? "Netboot disabled" : currentName || "No image selected",
    detail: !netboot ? "Netboot status unavailable"
      : catalogUnloaded ? netboot.catalogError || "See the Boot section"
      : netboot.controlStatus === "failed" ? `Last change failed: ${netboot.controlError || "see Boot"}`
      : hardware?.netboot_interface && hardware.netboot_interface_present === false
        ? `Configured interface ${hardware.netboot_interface} is absent; connect a dedicated target network port`
        : `${typeof netboot.imageCount === "number" ? netboot.imageCount : 0} catalog entr${netboot.imageCount === 1 ? "y" : "ies"}`,
  });

  const rescue = rescueStatus(state.netdisk);
  const rescueState = rescue?.status;
  rows.push({
    id: "rescue", label: "Rescue", tab: "boot",
    tone: rescueState === "ready_for_validation" ? "ok" : rescueState === "incomplete" ? "warn" : "unknown",
    value: rescueState === "ready_for_validation" ? "Prepared, not yet validated"
      : rescueState === "incomplete" ? "Partly prepared" : rescueState === "not_configured" ? "Not configured" : "Unknown",
    detail: !rescue ? "Rescue storage status unavailable"
      : rescue.prerequisite ? `${rescue.kind} · ${rescue.pending}`
      : rescue.backend === "iscsi" ? `iSCSI service ${rescue.configured ? "configured" : "missing"} · Session unconfirmed`
      : `Bundle ${rescue.bundlePresent ? "present" : "missing"} · ${rescue.label} ${rescue.configured ? "configured" : "missing"}`,
  });

  if (state.capabilities?.bmc === true) {
    const bmc = state.bmc;
    const live = bmc?.reachable === true && bmc?.stale === false;
    rows.push({
      id: "bmc", label: "BMC", tab: "monitoring",
      tone: bmc === undefined ? "unknown" : live ? "ok" : bmc?.reachable ? "warn" : "fault",
      value: bmc === undefined ? "Checking…" : !bmc ? "Unavailable" : live ? "Reachable" : bmc.reachable ? "Stale" : "Unreachable",
      detail: bmc === undefined ? "Waiting for the telemetry sidecar" : !bmc ? "The telemetry sidecar did not answer"
        : `Observed ${typeof bmc.observed_at === "string" ? bmc.observed_at : "never"}` +
          (typeof bmc.power?.state === "string" ? ` · reports power ${bmc.power.state}` : ""),
    });
  } else {
    const server = consoleFleetBmc(state);
    rows.push(server ? { id: "bmc", label: "BMC", tab: "monitoring",
      tone: server.state === "attention" ? "warn" : server.state === "unreachable" ? "fault" : "ok",
      value: server.state === "attention" ? "Needs attention" : server.state === "unreachable" ? "Unavailable"
        : server.state === "unknown" ? "Checking" : "Reachable",
      detail: server.error || `${server.name} · ${server.bmc || "IPMI"}${server.checked ? ` · checked ${server.checked}` : ""}`,
    } : { id: "bmc", label: "BMC", tone: "unknown", value: "Not configured",
      detail: "Add a BMC server on the Hub page" });
  }

  const machines = Array.isArray(state.inventory?.machines) ? state.inventory.machines : [];
  const machine = machines[machines.length - 1];
  rows.push({
    id: "inventory", label: "Inventory", tab: "inventory",
    tone: machine ? "ok" : "unknown",
    value: machine ? (machine.system?.product || machine.board?.name || machine.machine_id || "Recorded") : "None recorded",
    detail: machine ? `Reviewed snapshot observed ${machine.observed_at || "at an unknown time"}`
      : "Import a reviewed rescue-inventory snapshot",
  });

  const finding = state.observation?.memory_finding;
  const confidence = typeof finding?.confidence === "number" ? finding.confidence : null;
  rows.push({
    id: "memory", label: "Memory", tab: "diagnose",
    tone: !finding ? "unknown" : confidence !== null && confidence >= 0.7 ? "fault" : "warn",
    value: !finding ? "No finding recorded"
      : `${finding.slot_label || "Unknown slot"}${confidence === null ? "" : ` · confidence ${confidence.toFixed(2)}`}`,
    detail: !finding ? "Recorded findings appear here"
      : `Recorded ${finding.recorded_at || "at an unknown time"} by ${finding.recorded_by || "unknown"}`,
  });

  const monitor = consoleMonitorStatus(state.alerts, Date.now());
  rows.push({ id: "monitor", label: "Monitor", tab: "activity", tone: monitor.tone,
              value: monitor.label, detail: monitor.detail });

  const audit = state.lastAudit;
  rows.push({
    id: "activity", label: "Last action", tab: "activity",
    tone: "unknown",
    value: audit && typeof audit.action === "string"
      ? `${audit.action}${typeof audit.result === "string" && audit.result ? ` · ${audit.result}` : ""}`
      : "None recorded",
    detail: audit ? `${audit.user || "unknown"} · ${audit.ts || "time unavailable"}` : "Control actions are logged here",
  });
  return rows;
}

function overviewTriage(state) {
  if (state.bmcVideoSource && !state.triagePreview?.next_test) return {
    cause: "bmc_video_unconfirmed",
    hypothesis: "BMC video source selected",
    evidence: "The iKVM transport is available",
    testId: "check_target_display",
    test: "Inspect the target image in the BMC console",
    uncertainty: "The connection does not prove that a target frame is visible.",
  };
  const observation = { ...(state.observation || {}) };
  if (state.capabilities?.bmc === true && state.bmc) {
    observation.bmc_health = { reachable: state.bmc.reachable === true, stale: state.bmc.stale !== false };
    if (Array.isArray(state.bmcSensors?.sensors)) observation.bmc_sensors = state.bmcSensors.sensors;
  }
  const causes = {
    power_path: "Target appears to be powered off",
    boot_device: "Firmware reports no bootable device",
    no_signal_capture: "No fresh video from the target",
    dimm_ecc: "A recorded memory finding points at a DIMM",
    fan_failure: "The BMC flags a fan",
    overtemp: "The BMC flags a temperature",
    power_supply: "The BMC flags a supply or voltage rail",
    unknown: "Nothing observed distinguishes a fault",
  };
  const result = state.triagePreview?.next_test && Array.isArray(state.triagePreview.hypotheses)
    ? state.triagePreview : triageRecommend(observation);
  const hypothesis = result.hypotheses[0];
  const test = result.next_test;
  return {
    cause: hypothesis.cause,
    hypothesis: causes[hypothesis.cause] || hypothesis.cause,
    evidence: hypothesis.evidence.join("; "),
    test: test.method === "manual" ? `Run ${test.command} from the rescue console`
      : `${test.method} ${test.path}`,
    testId: test.id,
    uncertainty: hypothesis.uncertainty,
  };
}

function overviewVitalsItems(state, options) {
  if (typeof kvmServerVitals === "undefined" || !kvmServerVitals) return [];
  const opts = options || {};
  const servers = Array.isArray(state?.fleet?.servers) ? state.fleet.servers : [];
  let targetName = opts.assigned || null;
  const match = /^#console=([^&]+)$/.exec(opts.hash || "");
  if (match) {
    try { targetName = decodeURIComponent(match[1]); } catch { targetName = null; }
  }
  const selected = targetName ? servers.find((server) => server && server.name === targetName) || null
    : (typeof consoleFleetBmc === "function" ? consoleFleetBmc(state) : null);
  const useBmcSidecar = state?.capabilities?.bmc === true && !match;
  const machines = Array.isArray(state?.inventory?.machines) ? state.inventory.machines : [];
  const latestMachine = machines.length ? machines[machines.length - 1] : null;
  const inventoryMachine = selected
    ? (selected.inventory_id ? machines.find((m) => m && m.machine_id === selected.inventory_id) || null : null)
    : (useBmcSidecar ? latestMachine : null);
  if (selected || useBmcSidecar) {
    return kvmServerVitals.serverVitalsModel(selected || {}, {
      sensors: useBmcSidecar ? state?.bmcSensors?.sensors : undefined,
      observedAt: useBmcSidecar ? state?.bmc?.observed_at : undefined,
      stale: useBmcSidecar ? state?.bmc?.stale !== false : undefined,
      pollSeconds: state?.fleet?.poll_seconds,
      recovery: state?.recovery,
      inventoryMachine,
      hubStorage: state?.hubStorage,
      tempUnit: opts.tempUnit,
      nowS: opts.nowS,
    });
  }
  const hubItem = state?.hubStorage ? kvmServerVitals.hubStorageVital(state.hubStorage, opts) : null;
  return hubItem ? [hubItem] : [];
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", () => {
    const vitalsList = document.getElementById("overview-vitals");
    const table = document.getElementById("overview-status");
    const updated = document.getElementById("overview-updated");
    const triageCard = document.getElementById("triage-card");
    const rescueBadge = document.getElementById("rescue-status");
    const rescueChecks = document.getElementById("rescue-checks");
    const attention = document.getElementById("attention-list");
    const attentionMeta = document.getElementById("attention-meta");

    // Status arrives every few seconds; rebuild a block only when its content changed.
    const rendered = {};
    function changed(key, value) {
      const signature = JSON.stringify(value) ?? "";
      if (rendered[key] === signature) return false;
      rendered[key] = signature;
      return true;
    }

    let latestState = null;
    let assignedServer = null;
    const rackScene = typeof document.querySelector === "function" ? document.querySelector(".rack-scene") : null;
    function readAssigned(layout) {
      const item = layout?.racks?.flatMap((rack) => rack.items || []).find((entry) => entry && entry.console === true);
      const next = item?.server || null;
      if (next === assignedServer) return;
      assignedServer = next;
      if (latestState) renderVitals(latestState, true);
    }
    if (rackScene) {
      readAssigned(rackScene.rackLayout);
      rackScene.addEventListener("rack:layout", (event) => {
        const before = historyTarget();
        readAssigned(event.detail);
        if (historyTarget() !== before) refreshHistory();
      });
    }

    function renderVitals(state, force = false) {
      if (!vitalsList || typeof kvmServerVitals === "undefined" || !kvmServerVitals) return;
      const hash = typeof location !== "undefined" ? location.hash || "" : "";
      const items = overviewVitalsItems(state, { hash, assigned: assignedServer });
      if (!force && !changed("vitals", items)) return;
      if (force) rendered.vitals = JSON.stringify(items) ?? "";
      kvmServerVitals.renderVitalsStrip(vitalsList, items);
    }

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("hashchange", () => { if (latestState) renderVitals(latestState, true); });
    }
    document.addEventListener("kvm-temp-unit", () => { if (latestState) renderVitals(latestState, true); });

    // Telemetry history graphs: fetched at a slow cadence for the console target,
    // drawn by telemetry_graphs.js. Never blocks or fakes anything: a failed fetch
    // just leaves the content hidden. panel_tabs.js owns the section's own hidden flag.
    const historyContent = document.getElementById("overview-history-content");
    const historyBody = document.getElementById("overview-history-body");
    const historyMeta = document.getElementById("overview-history-meta");
    function historyTarget() {
      const hash = typeof location !== "undefined" ? location.hash || "" : "";
      const match = /^#console=([^&]+)$/.exec(hash);
      if (match) {
        try { return decodeURIComponent(match[1]); } catch { return null; }
      }
      return assignedServer;
    }
    let historyFetchSeq = 0;
    let historyName = null;
    function clearHistory() {
      historyContent.hidden = true;
      historyBody.replaceChildren();
    }
    async function refreshHistory() {
      if (!historyContent || !historyBody || typeof kvmTelemetryGraphs === "undefined") return;
      const name = historyTarget();
      // Another target's graphs go before the new fetch, not when (or if) it answers.
      if (name !== historyName) { historyName = name; clearHistory(); }
      if (!name) return;
      const seq = ++historyFetchSeq;
      try {
        const response = await fetch(`/hub/api/telemetry/${encodeURIComponent(name)}`,
                                     { credentials: "same-origin" });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const payload = await response.json();
        if (seq !== historyFetchSeq || historyTarget() !== name) return;  // target changed mid-flight
        const renderedAny = kvmTelemetryGraphs.renderInto(historyBody, payload);
        historyContent.hidden = false;
        if (historyMeta) {
          const oldest = Object.values(payload.series || {}).flat().map((p) => p[0]).sort((a, b) => a - b)[0];
          historyMeta.textContent = renderedAny && oldest
            ? `since ${new Date(oldest * 1000).toLocaleString()}`
            : "no samples yet";
        }
      } catch {
        if (seq === historyFetchSeq) clearHistory();
      }
    }
    if (historyContent) {
      refreshHistory();
      setInterval(refreshHistory, 60000);
      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("hashchange", refreshHistory);
      }
    }

    function openTab(tab) {
      const button = document.querySelector(`[data-tab-button="${tab}"]`);
      if (button && !button.hidden) button.click();
    }

    // Rows and alerts that open a section work from the keyboard too.
    function linkToTab(node, tab) {
      node.dataset.tab = tab;
      node.setAttribute("role", "button");
      node.setAttribute("tabindex", "0");
      node.addEventListener("click", () => openTab(tab));
      node.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        openTab(tab);
      });
    }

    function row(label, value, detail, tone, tab) {
      const wrap = document.createElement("div");
      wrap.className = "status-row";
      wrap.dataset.tone = tone;
      const term = document.createElement("dt");
      term.textContent = label;
      const data = document.createElement("dd");
      const strong = document.createElement("strong");
      strong.textContent = value;
      data.appendChild(strong);
      if (detail) {
        const small = document.createElement("small");
        small.textContent = detail;
        data.appendChild(small);
      }
      wrap.append(term, data);
      if (tab) {
        wrap.title = "Open this section";
        linkToTab(wrap, tab);
      }
      return wrap;
    }

    document.addEventListener("console:status", (event) => {
      const state = event.detail;
      latestState = state;
      renderVitals(state);
      const rows = table ? overviewRows(state) : null;
      if (table && changed("rows", rows)) {
        table.replaceChildren(...rows.map((item) =>
          row(item.label, item.value, item.detail, item.tone, item.tab)));
      }
      if (updated) updated.textContent = `Updated ${new Date(state.updatedAt).toLocaleTimeString()}`;

      if (attention) {
        // The monitor knows how long each alert has been open; the console does not.
        const since = new Map((Array.isArray(state.alerts?.active) ? state.alerts.active : [])
          .filter((item) => item && typeof item.id === "string").map((item) => [item.id, item.since]));
        const alerts = consoleAlerts(state).map((alert) => since.get(alert.id)
          ? { ...alert, detail: `${alert.detail} Open since ${since.get(alert.id)}.` } : alert);
        if (attentionMeta) attentionMeta.textContent = alerts.length ? `${alerts.length} to review` : "All clear";
        if (changed("alerts", alerts)) attention.replaceChildren(...(alerts.length ? alerts : [{
          severity: "ok", title: "Nothing needs attention",
          detail: "No fault was observed. This is not a health guarantee.",
        }]).map((alert) => {
          const item = document.createElement("li");
          item.dataset.tone = alert.severity;
          const heading = document.createElement("span");
          heading.className = "record-title";
          heading.textContent = alert.title;
          const detail = document.createElement("span");
          detail.textContent = alert.detail;
          item.append(heading, detail);
          if (alert.tab) linkToTab(item, alert.tab);
          return item;
        }));
      }

      if (triageCard) {
        try {
          const triage = overviewTriage(state);
          triageCard.dataset.cause = triage.cause;
          document.getElementById("triage-hypothesis").textContent = triage.hypothesis;
          document.getElementById("triage-test").textContent = `${triage.testId} → ${triage.test}`;
          document.getElementById("triage-uncertainty").textContent =
            (triage.evidence ? `${triage.evidence}. ` : "") + triage.uncertainty;
        } catch (error) {
          document.getElementById("triage-hypothesis").textContent = `Recommendation unavailable: ${error.message}`;
          document.getElementById("triage-test").textContent = "";
          document.getElementById("triage-uncertainty").textContent = "";
        }
      }

      if (rescueBadge && rescueChecks && changed("rescue", state.netdisk ?? null)) {
        const rescue = rescueStatus(state.netdisk);
        const status = rescue?.status;
        rescueBadge.dataset.tone = status === "ready_for_validation" ? "ok" : status === "incomplete" ? "warn" : "unknown";
        rescueBadge.textContent = status === "ready_for_validation" ? "Ready to validate"
          : status === "incomplete" ? "Incomplete" : status === "not_configured" ? "Not configured" : "Unavailable";
        const check = (label, done, pending = "") =>
          row(label, done === true ? "Yes" : done === false ? "No" : "Unknown",
            done === true ? "" : pending, done === true ? "ok" : "unknown");
        const checks = [];
        if (rescue) {
          if (rescue.prerequisite) {
            checks.push(row("Next check", rescue.kind, rescue.pending, "unknown"));
          }
          checks.push(check("Bundle", rescue.bundlePresent));
          if (rescue.backend !== "unknown") checks.push(check(rescue.label, rescue.configured));
          if (rescue.backend === "iscsi") {
            const pkg = rescue.initiatorPackage;
            checks.push(check("open-iscsi package", pkg === "present" ? true : pkg === "missing" ? false : null),
              check("iSCSI service responding", rescue.daemonRunning),
              check("Boot portal matches", rescue.portalMatched),
              check("Matching LUN 1 exported", rescue.lunExported),
              check("Single allowed client", rescue.initiatorMatched),
              check("Rescue session confirmed", rescue.sessionConfirmed));
          }
          checks.push(check("Target mount", rescue.targetMountVerified, "Not confirmed from a booted target"),
            check("Persistence", rescue.persistenceVerified, "No marker verified after a reboot"));
        } else {
          checks.push(row("Status", "Unavailable", "The server did not report rescue storage status", "unknown"));
        }
        rescueChecks.replaceChildren(...checks);
      }
    });
  });
}
