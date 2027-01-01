const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const web = (name) => fs.readFileSync(path.join(__dirname, "../web", name), "utf8");

// Load scripts into one context without a document so only their pure
// functions are defined, the way the browser shares globals between them.
function pure(...names) {
  const context = vm.createContext({ Number, Array, Math, JSON });
  // capture_eligibility.js defines only the pure function and is loaded first on the page;
  // mirroring that here keeps console_status.js and overview.js resolvable.
  vm.runInContext(web("capture_eligibility.js"), context);
  for (const name of names) vm.runInContext(web(name), context);
  return context;
}

test("console triage rules agree with the shared agent cases", () => {
  const context = pure("triage_rules.js");
  const { triageRecommend } = context;
  const { cases, catalog } = JSON.parse(fs.readFileSync(path.join(__dirname, "../agent/triage-cases.json"), "utf8"));
  const plain = value => JSON.parse(JSON.stringify(value));
  assert.deepEqual(plain(vm.runInContext("TRIAGE_TESTS", context)), catalog);
  assert.deepEqual([...new Set(cases.map(item => item.next_test))].sort(), Object.keys(catalog).sort());
  for (const item of cases) {
    const result = triageRecommend(item.observation);
    assert.deepEqual(Array.from(result.hypotheses, h => h.cause), item.causes, item.name);
    const evidence = result.hypotheses[0].evidence;
    if (item.evidence_prefix === null) assert.equal(evidence.length, 0, item.name);
    else assert.ok(evidence[0].startsWith(item.evidence_prefix), item.name);
    assert.ok(Object.hasOwn(catalog, item.next_test), item.name);
    assert.deepEqual(plain(result.next_test), {
      id: item.next_test, ...catalog[item.next_test], approval_required: false,
    }, item.name);
    assert.equal(result.automatic_actions.length, 0, item.name);
    assert.equal(result.destructive_actions_enabled, false, item.name);
    assert.equal(result.next_test.approval_required, false, item.name);
  }
  assert.throws(() => triageRecommend({ power: "off" }), /power must be an object/);
  assert.throws(() => triageRecommend([]), /observation must be an object/);
});

test("EDAC snapshot drafts the worst DIMM and never overstates confidence", () => {
  const { draftFindingsFromEdac } = pure("edac_finding.js");
  const snapshot = { machine_id: "target-01", source: "linux_edac", observed_at: "2026-11-16T10:02:00Z",
    status: "observed", controllers: [
      { id: "mc0", corrected: 0, uncorrected: 0, dimms: [{ id: "dimm0", label: "A1", corrected: 0, uncorrected: 0 }] },
      { id: "mc1", corrected: 40, uncorrected: 1, dimms: [
        { id: "dimm5", label: null, corrected: 2, uncorrected: 0 },
        { id: "dimm4", label: "P2-DIMME1", corrected: 37, uncorrected: 1 },
        { id: "dimm6", label: "P2-DIMMF1", corrected: null, uncorrected: null },
      ] },
    ] };
  const result = draftFindingsFromEdac(snapshot);
  assert.deepEqual([...result.drafts.map((draft) => draft.locator)], ["mc1/dimm4", "mc1/dimm5"]);
  assert.equal(result.drafts[0].slot_label, "P2-DIMME1");
  assert.equal(result.drafts[0].confidence, 0.8);
  assert.match(result.drafts[0].evidence, /^rescue-edac 2026-11-16T10:02:00Z: mc1\/dimm4 corrected=37 uncorrected=1; label P2-DIMME1$/);
  assert.ok(result.drafts[0].evidence.length <= 512);
  assert.equal(result.drafts[1].slot_label, "unknown");
  assert.equal(result.drafts[1].confidence, 0.3);
  assert.equal(result.unattributed, 1);
  assert.match(result.summary, /Drafted mc1\/dimm4.*mc1\/dimm5.*1 further error/);
  assert.ok(result.drafts.every((draft) => draft.confidence < 1));

  const clean = draftFindingsFromEdac({ ...snapshot, controllers: [snapshot.controllers[0]] });
  assert.equal(clean.drafts.length, 0);
  assert.match(clean.summary, /No corrected or uncorrected errors/);
  const unavailable = draftFindingsFromEdac({ machine_id: "target-01", source: "linux_edac",
                                              status: "unavailable", controllers: [] });
  assert.match(unavailable.summary, /says nothing about memory health/);

  assert.throws(() => draftFindingsFromEdac({ source: "linux_dmi", machine_id: "target-01" }), /rescue-edac/);
  assert.throws(() => draftFindingsFromEdac({ source: "linux_edac", machine_id: "Bad Id", controllers: [] }), /target ID/);
  assert.throws(() => draftFindingsFromEdac({ source: "linux_edac", machine_id: "target-01" }), /controllers/);
});

test("EDAC draft form fills the finding form but records nothing itself", async () => {
  const form = Object.assign(element("form"), { elements: { snapshot: { value: "" } } });
  const target = Object.assign(element("form"), { elements: {
    machine_id: element("input"), slot_label: element("input"), locator: element("input"),
    evidence: element("textarea"), confidence: element("input") } });
  const nodes = { "edac-draft-form": form, "edac-draft-status": element(), "memory-finding-form": target };
  const document = documentDouble(nodes);
  let fetched = 0;
  vm.runInNewContext(web("edac_finding.js"), { document, JSON, Number, Array, Math, fetch: () => { fetched++; } });
  await document.ready();

  form.elements.snapshot.value = "{not json";
  form.listeners.submit({ preventDefault() {} });
  assert.match(nodes["edac-draft-status"].textContent, /Invalid snapshot/);
  assert.equal(target.elements.machine_id.value, "");

  form.elements.snapshot.value = JSON.stringify({ machine_id: "target-01", source: "linux_edac",
    observed_at: "2026-11-16T10:02:00Z", status: "observed",
    controllers: [{ id: "mc0", corrected: 3, uncorrected: 0,
                    dimms: [{ id: "dimm2", label: "A2", corrected: 3, uncorrected: 0 }] }] });
  form.listeners.submit({ preventDefault() {} });
  assert.equal(target.elements.machine_id.value, "target-01");
  assert.equal(target.elements.slot_label.value, "A2");
  assert.equal(target.elements.locator.value, "mc0/dimm2");
  assert.equal(target.elements.confidence.value, "0.5");
  assert.match(target.elements.evidence.value, /mc0\/dimm2 corrected=3/);
  assert.equal(fetched, 0);
});

test("latest imported EDAC loads for review without recording a finding", async () => {
  const form = Object.assign(element("form"), { elements: { snapshot: { value: "" } } });
  const load = element("button");
  const target = element("form");
  const nodes = { "edac-draft-form": form, "edac-draft-status": element(),
                  "memory-finding-form": target, "edac-load-latest": load };
  const document = documentDouble(nodes);
  let observation = { machine_id: "target-01", source: "linux_edac",
    observed_at: "2026-12-11T12:00:00Z", status: "observed", controllers: [] };
  const calls = [];
  const fetch = async (url, options) => {
    calls.push([url, options]);
    return { ok: true, json: async () => observation };
  };
  vm.runInNewContext(web("edac_finding.js"), { document, JSON, Number, Array, Math, fetch });
  await document.ready();
  await load.listeners.click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "/api/diagnostics/edac/latest");
  assert.equal(calls[0][1].credentials, "same-origin");
  assert.equal(JSON.parse(form.elements.snapshot.value).machine_id, "target-01");
  assert.match(nodes["edac-draft-status"].textContent, /Review the JSON/);
  assert.equal(load.disabled, false);

  observation = null;
  await load.listeners.click();
  assert.match(nodes["edac-draft-status"].textContent, /No imported EDAC/);
  assert.equal(form.elements.snapshot.value, "");
});

test("imported EDAC history lets the operator choose a target and time", async () => {
  const form = Object.assign(element("form"), { elements: { snapshot: { value: "" } } });
  const browse = element("button");
  const list = element("ul");
  const nodes = { "edac-draft-form": form, "edac-draft-status": element(),
                  "memory-finding-form": element("form"),
                  "edac-browse-imported": browse, "edac-imported-list": list };
  const document = documentDouble(nodes);
  const observations = ["target-01", "target-02"].map((machine_id, index) => ({
    machine_id, source: "linux_edac", status: "observed", controllers: [],
    observed_at: `2026-12-11T12:0${index}:00Z`,
  }));
  const calls = [];
  const fetch = async (url, options) => {
    calls.push([url, options]);
    return { ok: true, json: async () => ({ observations }) };
  };
  vm.runInNewContext(web("edac_finding.js"), { document, JSON, Number, Array, Math, fetch });
  await document.ready();
  await browse.listeners.click();
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], "/api/diagnostics/edac/history");
  assert.equal(calls[0][1].credentials, "same-origin");
  assert.equal(list.children.length, 2);
  assert.match(text(list.children[0]), /target-02.*12:01/);
  await list.children[1].children[0].listeners.click();
  assert.equal(JSON.parse(form.elements.snapshot.value).machine_id, "target-01");
  assert.match(nodes["edac-draft-status"].textContent, /Review the JSON/);
  assert.equal(browse.disabled, false);
});

const healthy = {
  observation: { power: { state: "on", source: "gpio_led" }, video_health: { ok: true, last_frame_age_s: 0.2 },
                 input: { transport: "uart", ready: true }, memory_finding: null },
  netboot: { enabled: true, controlStatus: "idle", imageCount: 2, current: { id: "a1", name: "Alpine rescue" } },
  netdisk: { nfs: { bundlePresent: true, exportConfigured: true, status: "ready_for_validation" } },
  capabilities: { bmc: true },
  bmc: { reachable: true, stale: false, observed_at: "2026-11-16T10:00:00+00:00", power: { state: "on" } },
  inventory: { machines: [{ machine_id: "target-01", observed_at: "2026-11-16T09:30:00Z",
                            system: { product: "X10DRU-i+" } }] },
  lastAudit: { action: "reset", result: "ok", user: "admin", ts: "2026-11-16T10:01:00Z" },
};

test("status pills and machine title reflect observed state without guessing", () => {
  const { consolePills, consoleMachineTitle } = pure("console_status.js");
  const byId = (state) => Object.fromEntries(consolePills(state).map((pill) => [pill.id, pill]));

  let pills = byId(healthy);
  assert.deepEqual([pills.power.value, pills.video.value, pills.netboot.value, pills.bmc.value],
                   ["On", "Live", "Enabled", "Reachable"]);
  assert.ok(Object.values(pills).every((pill) => pill.tone === "ok"));
  assert.equal(consoleMachineTitle(healthy), "target-01 · X10DRU-i+");

  pills = byId({ capabilities: { bmc: false } });
  assert.deepEqual([pills.power.value, pills.video.value, pills.netboot.value], ["Unknown", "Unknown", "Unknown"]);
  assert.equal(pills.bmc, undefined);
  assert.equal(consoleMachineTitle({}), "Target not inventoried");

  pills = byId({ ...healthy,
    observation: { power: { state: "off" }, video_health: { ok: false, last_frame_age_s: null } },
    netboot: { enabled: true, controlStatus: "failed" }, bmc: null });
  assert.deepEqual([pills.power.tone, pills.video.value, pills.netboot.tone, pills.bmc.value],
                   ["off", "No signal", "fault", "Unavailable"]);
  assert.equal(byId({ ...healthy, bmc: undefined }).bmc.tone, "unknown");
  assert.equal(byId({ ...healthy, bmc: { reachable: true, stale: true } }).bmc.tone, "warn");
});

test("configured GPIO alone does not claim an active IP-KVM path", () => {
  const { consoleControlPath } = pure("console_status.js");
  const noSignal = { observation: { video_health: { ok: false }, input: { ready: false } } };
  for (const capabilities of [undefined, {}, { gpio: false }, { gpio: true }]) {
    const path = consoleControlPath({ ...noSignal, capabilities });
    assert.equal(path.id, "none");
    assert.equal(path.tone, "warn");
  }
  assert.equal(consoleControlPath({ ...noSignal, capabilities: { gpio: true },
    observation: { video_health: { ok: true }, input: { ready: false } } }).id, "ipkvm");
  assert.equal(consoleControlPath({ ...noSignal, capabilities: { gpio: true },
    observation: { video_health: { ok: false }, input: { ready: true } } }).id, "ipkvm");
});

test("BMC configuration and live health remain separate panel states", () => {
  const { consolePills, consoleControlPath } = pure("console_status.js");
  const base = { observation: { video_health: { ok: false }, input: { ready: false } } };
  const cases = [
    [undefined, undefined, "none", undefined],
    [{ bmc: false }, undefined, "none", undefined],
    [{ bmc: true }, undefined, "pending", "Checking"],
    [{ bmc: true }, { reachable: false, stale: false }, "fallback", "Unreachable"],
    [{ bmc: true }, { reachable: true, stale: false }, "bmc", "Reachable"],
  ];
  for (const [capabilities, bmc, path, pill] of cases) {
    const state = { ...base, capabilities, bmc };
    assert.equal(consoleControlPath(state).id, path);
    assert.equal(consolePills(state).find((item) => item.id === "bmc")?.value, pill);
  }
});

test("overview rows describe each subsystem and feed BMC and memory into triage", () => {
  const { overviewRows, overviewTriage } = pure("triage_rules.js", "console_status.js", "overview.js");
  const rows = (state) => Object.fromEntries(overviewRows(state).map((row) => [row.id, row]));

  let view = rows(healthy);
  assert.equal(view.power.value, "On");
  assert.equal(view.input.value, "Ready");
  assert.match(view.input.detail, /Input emulator over serial/);
  assert.equal(rows({ observation: { input: { transport: "gadget", ready: false } } }).input.value, "Unavailable");
  // With the emulator's status channel the row says what it reported.
  const emulator = (input) => rows({ observation: { input: { transport: "uart", ...input } } }).input;
  const ready = emulator({ ready: true, state: "ready", emulator: { firmware: "1.1",
                           leds: { num_lock: true, caps_lock: true, scroll_lock: false } } });
  assert.deepEqual([ready.value, ready.detail], ["Ready", "Input emulator 1.1 enumerated by the target · Num, Caps Lock on"]);
  assert.match(emulator({ ready: false, state: "no_status", emulator: null }).detail, /no status \(firmware 1\.0/);
  assert.equal(emulator({ ready: false, state: "stale", emulator: { firmware: "1.1", status_age_s: 61.6 } }).detail,
               "Input emulator 1.1 stopped reporting 62 s ago");
  assert.match(emulator({ ready: false, state: "not_enumerated", emulator: { firmware: "1.1" } }).detail,
               /target has not enumerated/);
  assert.equal(emulator({ ready: false, state: "not_enumerated" }).value, "Unavailable");
  const busy = rows({ observation: { ...healthy.observation, action_in_progress: "power cycle" } });
  assert.equal(busy.power.detail, "Power cycle in progress");
  assert.equal(view.path.value, "BMC + IP-KVM");
  assert.equal(view.netboot.value, "Alpine rescue");
  assert.match(view.netboot.detail, /2 catalog entries/);
  // Not "No image selected": PXE clients still get the menu from before the catalog was damaged.
  const unloaded = rows({ ...healthy, netboot: { enabled: false, controlStatus: "idle", imageCount: 0, current: null,
                                                 catalogStatus: "degraded", catalogError: "the file is empty" } });
  assert.deepEqual([unloaded.netboot.tone, unloaded.netboot.value, unloaded.netboot.detail],
                   ["fault", "Boot catalog not loaded", "the file is empty"]);
  assert.equal(view.rescue.value, "Prepared, not yet validated");
  assert.equal(view.bmc.tab, "monitoring");
  assert.equal(view.inventory.value, "X10DRU-i+");
  assert.equal(view.memory.value, "No finding recorded");
  assert.match(view.activity.value, /reset · ok/);
  assert.equal(overviewTriage(healthy).cause, "unknown");

  const finding = { slot_label: "P2-DIMME1", confidence: 0.8, evidence: ["rescue-edac: uncorrected=1"],
                    recorded_at: "2026-11-16T10:05:00Z", recorded_by: "admin" };
  const faulted = { ...healthy, observation: { ...healthy.observation, memory_finding: finding } };
  view = rows(faulted);
  assert.equal(view.memory.tone, "fault");
  assert.match(view.memory.value, /P2-DIMME1 · confidence 0\.80/);
  assert.match(view.memory.detail, /admin/);
  // A live BMC makes the event log the first test; without one it falls back to EDAC.
  assert.equal(overviewTriage(faulted).testId, "read_bmc_events");
  assert.equal(overviewTriage({ ...faulted, bmc: { reachable: true, stale: true } }).testId, "collect_edac");
  assert.equal(overviewTriage({ ...faulted, capabilities: { bmc: false } }).testId, "collect_edac");
  assert.equal(overviewTriage({ ...faulted, triagePreview: {
    hypotheses: [{ cause: "power_supply", evidence: ["BMC VBAT warning"], uncertainty: "Verify" }],
    next_test: { id: "read_bmc_sensors", method: "GET", path: "/api/bmc/sensors" },
  } }).testId, "read_bmc_sensors");
  assert.match(overviewTriage({ ...faulted, capabilities: { bmc: false } }).test, /rescue-edac/);

  view = rows({ capabilities: { bmc: false } });
  assert.equal(view.bmc.value, "Not configured");
  assert.equal(view.bmc.tab, undefined);
  assert.equal(view.path.value, "No active control path");
  assert.equal(rows({ ...healthy, bmc: null }).path.value, "IP-KVM fallback");
  assert.equal(view.power.value, "Unknown");
  assert.equal(view.rescue.value, "Unknown");
  assert.equal(overviewTriage({ observation: { power: { state: "off" } } }).cause, "power_path");
});

test("overview explains absent capture, USB target, and netboot interface", () => {
  const { overviewRows, consoleAlerts } = pure("triage_rules.js", "console_status.js", "overview.js");
  const state = {
    observation: { power: { state: "on" }, video_health: { ok: false, last_frame_age_s: null },
      input: { transport: "gadget", ready: false }, hardware: { capture_device: false,
        usb_udc_state: "not attached", netboot_interface: "eth1", netboot_interface_present: false } },
    netboot: { enabled: false, imageCount: 0 },
  };
  const rows = Object.fromEntries(overviewRows(state).map((row) => [row.id, row]));
  assert.match(rows.video.detail, /No video capture device/);
  assert.match(rows.input.detail, /not attached/);
  assert.match(rows.netboot.detail, /eth1 is absent/);
  const titles = (value) => consoleAlerts(value).map((alert) => alert.title).join(" ");
  // Disabled netboot (the default) is not something to act on; enabled with no port is.
  assert.doesNotMatch(titles(state), /Netboot interface missing/);
  assert.match(titles({ ...state, netboot: { enabled: true, imageCount: 0 } }), /Netboot interface missing/);
});

test("input evidence separates binding, host state, transport readiness and target effect", () => {
  const { overviewRows, consoleAlerts, consoleInputEvidence } = pure("triage_rules.js", "console_status.js", "overview.js");
  const rows = (input) => Object.fromEntries(overviewRows({ observation: { input } }).map((row) => [row.id, row]));
  const gadgetInput = ({ controllerAvailable = true, binding = "bound", hostState = "configured",
                        attached = true, configured = true, suspended = false, localOpen = true,
                        transportReady = true, ready = true } = {}) => ({
    transport: "gadget", ready,
    evidence: {
      transport: "gadget",
      configured_binding: { state: binding, controller_available: controllerAvailable },
      host_attachment: { state: hostState, attached, configured, suspended },
      local_transport: { open: localOpen, keyboard_open: localOpen, mouse_open: localOpen },
      transport_ready: transportReady,
      last_valid_emulator_report: null,
      target_effect: { keystroke: "unobserved", evidence: null },
    },
  });

  const detached = gadgetInput({ hostState: "not attached", attached: false, configured: false,
                                 transportReady: false, ready: false });
  let input = rows(detached).input;
  assert.equal(input.value, "Unavailable");
  assert.match(input.detail, /no attached host; this does not prove that the cable is absent/);
  assert.match(input.detail, /No target input effect is attested/);
  assert.match(consoleAlerts({ observation: { input: detached } })[0].detail, /no attached host/);

  const noController = gadgetInput({ controllerAvailable: false, binding: "unconfigured", hostState: "unavailable",
                                     attached: false, configured: false, localOpen: false,
                                     transportReady: false, ready: false });
  input = rows(noController).input;
  assert.match(input.detail, /No USB device controller is available/);
  assert.match(consoleAlerts({ observation: { input: noController } })[0].detail,
               /No USB device controller is available/);

  const suspended = gadgetInput({ hostState: "suspended", configured: false, suspended: true,
                                  transportReady: false, ready: false });
  input = rows(suspended).input;
  assert.equal(input.value, "Unavailable");
  assert.match(input.detail, /host has suspended the gadget/);

  const unknown = gadgetInput({ hostState: "driver specific future state", attached: null, configured: null,
                                suspended: null, transportReady: null, ready: false });
  input = rows(unknown).input;
  assert.deepEqual([input.value, input.tone], ["Unproven", "unknown"]);
  assert.match(input.detail, /host state is unknown/);
  assert.equal(consoleAlerts({ observation: { input: unknown } })[0].title,
               "Keyboard and mouse output readiness unproven");

  const configuredInput = gadgetInput();
  input = rows(configuredInput).input;
  assert.deepEqual([input.value, input.tone], ["Transport ready", "ok"]);
  assert.match(input.detail, /bound and the host has configured it/);
  assert.match(input.detail, /no target input effect attested/);
  assert.doesNotMatch(input.detail, /keystroke accepted|input works|firmware support/i);
  assert.equal(consoleInputEvidence(configuredInput).targetEffect, "unobserved");
});

test("UART evidence keeps fresh and expired emulator reports separate from input effect", () => {
  const { overviewRows, consoleAlerts, consoleInputEvidence } = pure("triage_rules.js", "console_status.js", "overview.js");
  const rows = (input) => Object.fromEntries(overviewRows({ observation: { input } }).map((row) => [row.id, row]));
  const report = { firmware: "1.1", status_age_s: 0.2, sequence: 5, usb_configured: true, hears_hub: true,
                   send_failed: false, absolute_pointer: true, rx_errors: 0,
                   leds: { num_lock: true, caps_lock: false, scroll_lock: false } };
  const uartInput = ({ state, ready, emulator, hostState, attached, configured, transportReady }) => ({
    transport: "uart", ready, state, emulator,
    evidence: {
      transport: "uart",
      configured_binding: { state: "selected", controller_available: null },
      host_attachment: { state: hostState, attached, configured, suspended: null },
      local_transport: { open: true },
      transport_ready: transportReady,
      last_valid_emulator_report: emulator,
      target_effect: { keystroke: "unobserved", evidence: null },
    },
  });

  const fresh = uartInput({ state: "ready", ready: true, emulator: report, hostState: "configured",
                            attached: true, configured: true, transportReady: true });
  let input = rows(fresh).input;
  assert.deepEqual([input.value, input.tone], ["Transport ready", "ok"]);
  assert.match(input.detail, /reports USB enumeration and hub contact/);
  assert.match(input.detail, /Num Lock on/);
  assert.match(input.detail, /no target input effect attested/);
  assert.equal(consoleInputEvidence(fresh).emulatorReport.sequence, 5);

  const noStatus = uartInput({ state: "no_status", ready: false, emulator: null, hostState: "unknown",
                               attached: null, configured: null, transportReady: null });
  input = rows(noStatus).input;
  assert.deepEqual([input.value, input.tone], ["Unproven", "unknown"]);
  assert.match(input.detail, /sends no status/);
  assert.match(input.detail, /no target input effect attested/);
  const noStatusAlert = consoleAlerts({ observation: { input: noStatus } })[0];
  assert.equal(noStatusAlert.title, "Keyboard and mouse output readiness unproven");
  assert.match(noStatusAlert.detail, /firmware 1\.1 or later/);

  const staleReport = { ...report, status_age_s: 61.6 };
  const stale = uartInput({ state: "stale", ready: false, emulator: staleReport, hostState: "unknown",
                            attached: null, configured: null, transportReady: null });
  input = rows(stale).input;
  assert.deepEqual([input.value, input.tone], ["Unproven", "unknown"]);
  assert.match(input.detail, /stopped reporting 62 s ago/);
  assert.equal(consoleInputEvidence(stale).emulatorReport.sequence, 5);
  assert.match(consoleAlerts({ observation: { input: stale } })[0].detail, /stopped sending status/);
});

test("BMC video source suppresses HDMI and USB gadget warnings", () => {
  const { overviewRows, overviewTriage, consoleAlerts, consolePills } = pure("triage_rules.js", "console_status.js", "overview.js");
  const unavailableGadget = { transport: "gadget", ready: false, evidence: {
    transport: "gadget",
    configured_binding: { state: "unconfigured", controller_available: false },
    host_attachment: { state: "unavailable", attached: false, configured: false, suspended: false },
    local_transport: { open: false, keyboard_open: false, mouse_open: false },
    transport_ready: false,
    last_valid_emulator_report: null,
    target_effect: { keystroke: "unobserved", evidence: null },
  } };
  const state = { bmcVideoSource: true, observation: { video_health: { ok: false },
    hardware: { capture_device: false, usb_udc_state: "unavailable" }, input: unavailableGadget } };
  assert.equal(consolePills(state).find((item) => item.id === "video").value, "BMC link");
  assert.equal(overviewRows(state).find((item) => item.id === "video").value, "BMC iKVM");
  assert.equal(consoleAlerts(state).some((item) => /video|keyboard/i.test(item.title)), false);
  assert.equal(overviewTriage(state).testId, "check_target_display");
  assert.equal(overviewRows(state).find((item) => item.id === "input").value, "BMC iKVM");
  assert.match(overviewRows(state).find((item) => item.id === "input").detail, /sent through the BMC session/);

  // The BMC console remains the selectable input path for every gadget host
  // state, including the ones whose transport readiness is only unknown.
  const boundGadget = (hostAttachment, transportReady) => ({
    ...unavailableGadget,
    evidence: {
      ...unavailableGadget.evidence,
      configured_binding: { state: "bound", controller_available: true },
      host_attachment: hostAttachment,
      local_transport: { open: true, keyboard_open: true, mouse_open: true },
      transport_ready: transportReady,
    },
  });
  const fallbackState = (gadget) => ({ ...state, observation: { ...state.observation, input: gadget } });
  for (const gadget of [
    boundGadget({ state: "not attached", attached: false, configured: false, suspended: false }, false),
    boundGadget({ state: "suspended", attached: true, configured: false, suspended: true }, false),
    boundGadget({ state: "driver specific future state", attached: null, configured: null, suspended: null }, null),
  ]) {
    const fallback = fallbackState(gadget);
    assert.equal(overviewRows(fallback).find((item) => item.id === "input").value, "BMC iKVM");
    assert.equal(consoleAlerts(fallback).some((item) => item.id === "input_unavailable"), false);
  }

  // A read-only server's console is not described as taking input.
  const input = overviewRows({ ...state, bmcVideoViewOnly: true }).find((item) => item.id === "input");
  assert.equal(input.value, "View only");
  assert.match(input.detail, /view only \(access = read\): its keyboard and mouse are not sent/);
});

test("power availability and API errors are explained to the operator", () => {
  const context = pure("power_controls.js");
  const { powerActionAvailability, describeApiError } = context;
  assert.deepEqual({ ...powerActionAvailability("on") },
                   { on: false, off: true, force_off: false, cycle: true, reset: true, pulse: true, cmos: false });
  assert.deepEqual({ ...powerActionAvailability("off") },
                   { on: true, off: false, force_off: false, cycle: true, reset: true, pulse: true, cmos: true });
  assert.deepEqual({ ...powerActionAvailability("unknown") },
                   { on: false, off: false, force_off: false, cycle: false, reset: true, pulse: true, cmos: false });
  // Through the BMC nothing is offered that would act on an off or unknown machine.
  assert.deepEqual({ ...powerActionAvailability("on", true) },
                   { on: false, off: true, force_off: true, cycle: true, reset: true, pulse: true, cmos: false });
  assert.deepEqual({ ...powerActionAvailability("off", true) },
                   { on: true, off: false, force_off: false, cycle: false, reset: false, pulse: true, cmos: true });
  const { powerViaBmc, powerRequest } = context;
  const live = { capabilities: { bmc: true }, bmc: { reachable: true, stale: false, powerControl: true } };
  assert.equal(powerViaBmc(live), true);
  assert.equal(powerViaBmc({ ...live, bmc: { ...live.bmc, powerControl: false } }), false);
  assert.equal(powerViaBmc({ ...live, bmc: { ...live.bmc, stale: true } }), false);
  assert.equal(powerViaBmc({ ...live, capabilities: { bmc: false } }), false);
  assert.equal(powerViaBmc({}), false);
  assert.deepEqual({ ...powerRequest("reset", true).body }, { action: "reset", via: "bmc" });
  assert.equal(powerRequest("reset", false).path, "/api/reset");
  assert.deepEqual({ ...powerRequest("pulse", true).body }, { action: "pulse" });
  assert.equal(powerRequest("force_off", false), null);
  assert.match(describeApiError(503, { error: "bmc_power_disabled" }), /switched off/);
  assert.match(describeApiError(409, { error: "power_led_on" }), /target is on/);
  assert.match(describeApiError(503, { error: "not_configured", message: "RESET_PIN not set" }), /not configured/);
  assert.equal(describeApiError(500, { error: "novel", message: "server text" }), "server text");
  assert.equal(describeApiError(502, null), "Request failed (HTTP 502).");
  assert.equal(describeApiError(409, { error: "busy", running: "image mount" }),
               "Not sent: image mount is still in progress. Try again when it finishes.");
  assert.match(describeApiError(409, { error: "busy" }), /another action is still in progress/);
  assert.deepEqual([...vm.runInContext("Object.keys(POWER_ACTIONS).sort()", context)],
                   ["cycle", "force_off", "off", "on", "pulse", "reset"]);
});

// Drive the Control tab with doubles: a dialog that the test accepts or cancels.
function powerHarness({ role = "admin", respond, hash, rack }) {
  const dialog = Object.assign(element("dialog"), {
    returnValue: "", open: false,
    showModal() { this.open = true; },
    close(value) { this.returnValue = value; this.open = false; this.listeners.close?.(); },
  });
  const buttons = ["on", "off", "cycle", "reset", "pulse", "force_off"].map((name) =>
    Object.assign(element("button"), { dataset: { powerAction: name } }));
  const nodes = {
    "confirm-dialog": dialog, "power-status": element(), "power-state": element(), "power-state-note": element(),
    "cmos-clear-btn": element("button"), "confirm-accept": element("button"), "confirm-cancel": element("button"),
    "confirm-text-field": element(), "confirm-text": element("input"), "confirm-title": element(),
    "confirm-body": element(), "confirm-text-label": element(),
  };
  const document = documentDouble(nodes, { querySelectorAll: () => buttons });
  const calls = [];
  const location = { hash, replace(url) { this.next = url; } };
  const windowListeners = {};
  const window = { rackConsoleMachine: rack, addEventListener(name, handler) { windowListeners[name] = handler; } };
  vm.runInNewContext(web("power_controls.js"), {
    document, JSON, CustomEvent: CustomEventDouble, setTimeout: () => {}, Boolean,
    location, window,
    fetch: async (url, options) => {
      calls.push([url, options]);
      const reply = await respond(url, JSON.parse(options.body));
      return { ok: reply.status < 400, status: reply.status, json: async () => reply.body };
    },
  });
  const setPower = (state, extra = {}) => document.dispatchEvent(new CustomEventDouble("console:status", {
    detail: { observation: { power: { state, source: "gpio_led" } }, me: { role },
                capabilities: { bmc: false, gpio: true }, ...extra } }));
  const button = (name) => buttons.find((item) => item.dataset.powerAction === name);
  const accept = (typed) => {
    if (typed !== undefined) { nodes["confirm-text"].value = typed; nodes["confirm-text"].listeners.input?.(); }
    if (nodes["confirm-accept"].disabled) return false;
    dialog.close("accept");
    return true;
  };
  const show = (next) => { location.hash = next; windowListeners.hashchange?.(); };
  const cable = (next) => {
    window.rackConsoleMachine = next;
    document.dispatchEvent(new CustomEventDouble("rack:console-machine", { detail: next }));
  };
  return { document, dialog, nodes, calls, setPower, button, accept, location, show, cable };
}

test("power actions require confirmation and only offer what the state allows", async () => {
  const h = powerHarness({ respond: () => ({ status: 200, body: { status: "ok" } }) });
  await h.document.ready();
  h.setPower("on");
  assert.equal(h.button("on").disabled, true);
  assert.equal(h.button("off").disabled, false);
  assert.equal(h.nodes["power-state"].textContent, "On");

  const cancelled = h.button("off").listeners.click();
  await settle();
  assert.equal(h.dialog.open, true);
  assert.equal(h.dialog.dataset.danger, "true");
  h.nodes["confirm-cancel"].listeners.click();
  await cancelled;
  assert.equal(h.calls.length, 0);

  const pressed = h.button("off").listeners.click();
  await settle();
  h.accept();
  await pressed;
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0][0], "/api/power");
  assert.equal(h.calls[0][1].method, "POST");
  assert.equal(h.calls[0][1].credentials, "same-origin");
  assert.deepEqual(JSON.parse(h.calls[0][1].body), { action: "off" });
  assert.equal(h.nodes["power-status"].dataset.tone, "ok");
  assert.equal(h.button("off").disabled, false);
  assert.ok(h.document.events.some((event) => event.type === "console:refresh"));

  h.setPower("unknown");
  assert.deepEqual(["on", "off", "cycle", "reset", "pulse"].map((name) => h.button(name).disabled),
                   [true, true, true, false, false]);
  assert.match(h.nodes["power-state-note"].textContent, /not configured or unreadable/);
});

test("with BMC power control, actions go through the BMC and follow its power state", async () => {
  const h = powerHarness({ respond: () => ({ status: 200, body: { status: "ok" } }) });
  await h.document.ready();
  h.setPower("unknown");
  assert.equal(h.button("force_off").hidden, true);

  // The LED sense line is unknown, but the BMC says the target is on.
  h.setPower("unknown", { capabilities: { bmc: true },
                          bmc: { reachable: true, stale: false, powerControl: true, power: { state: "on" } } });
  assert.equal(h.button("force_off").hidden, false);
  assert.deepEqual(["on", "off", "cycle", "reset", "force_off"].map((name) => h.button(name).disabled),
                   [true, false, false, false, false]);
  assert.match(h.nodes["power-state-note"].textContent, /through the BMC.*is on/);
  assert.equal(h.nodes["power-state"].textContent, "On");

  for (const name of ["reset", "force_off", "pulse"]) {
    const pressed = h.button(name).listeners.click();
    await settle();
    h.accept();
    await pressed;
  }
  assert.deepEqual(h.calls.map(([url, options]) => [url, JSON.parse(options.body)]), [
    ["/api/power", { action: "reset", via: "bmc" }],
    ["/api/power", { action: "force_off", via: "bmc" }],
    ["/api/power", { action: "pulse" }],            // the raw button press stays on the pins
  ]);

  // If the BMC stops answering, the controls fall back to the pins.
  h.setPower("on", { capabilities: { bmc: true }, bmc: { reachable: false, stale: true, powerControl: true } });
  assert.equal(h.button("force_off").hidden, true);
  const pressed = h.button("reset").listeners.click();
  await settle();
  h.accept();
  await pressed;
  assert.equal(h.calls.at(-1)[0], "/api/reset");
});

test("demotion closes a deferred confirmation and a stale identity poll cannot re-enable power", async () => {
  const h = powerHarness({ respond: () => ({ status: 200, body: { status: "ok" } }) });
  await h.document.ready();
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1 });
  assert.equal(h.button("off").disabled, false);

  const pressed = h.button("off").listeners.click();
  await settle();
  assert.equal(h.dialog.open, true);

  // The role changes while the confirmation is still undecided: the dialog is cancelled,
  // so accepting that old confirmation can never dispatch its mutation.
  h.setPower("on", { me: { user: "root", role: "viewer" }, identityGeneration: 2 });
  await pressed;
  assert.equal(h.dialog.open, false);
  assert.equal(h.calls.length, 0);
  assert.equal(h.button("off").disabled, true);

  // A delayed successful poll from before the demotion must not restore the old identity.
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1 });
  assert.equal(h.button("off").disabled, true);
  assert.equal(h.calls.length, 0);

  // Only a fresh authorized session re-enables the control.
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 3 });
  assert.equal(h.button("off").disabled, false);
});

test("a late mutation success from the prior identity is discarded", async () => {
  let release;
  const gated = new Promise((resolve) => { release = resolve; });
  const h = powerHarness({
    respond: (url) => url === "/api/power" ? gated : { status: 200, body: { status: "ok" } },
  });
  await h.document.ready();
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1 });

  const pressed = h.button("off").listeners.click();
  await settle();
  h.accept();
  await settle();
  assert.equal(h.calls.length, 1);

  h.setPower("on", { me: { user: "root", role: "viewer" }, identityGeneration: 2 });
  release({ status: 200, body: { status: "ok" } });
  await pressed;
  assert.notEqual(h.nodes["power-status"].dataset.tone, "ok");
  assert.equal(h.button("off").disabled, true);
  assert.ok(!h.document.events.some((event) => event.type === "console:refresh"));
});

test("a signed-out mutation closes pending authority and sends the page to login", async () => {
  const h = powerHarness({ respond: () => ({ status: 401, body: { error: "unauthorized" } }) });
  await h.document.ready();
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1 });
  const pressed = h.button("off").listeners.click();
  await settle();
  h.accept();
  await pressed;
  assert.equal(h.calls.length, 1);
  assert.equal(h.location.next, "/login.html?next=/");
  assert.equal(h.button("off").disabled, true);
  assert.match(h.nodes["power-status"].textContent, /session or role changed/);
});

test("a forbidden mutation expires the identity and requests a fresh role", async () => {
  const h = powerHarness({ respond: () => ({ status: 403, body: { error: "forbidden" } }) });
  await h.document.ready();
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1, identityRefresh: 1 });
  const pressed = h.button("off").listeners.click();
  await settle();
  h.accept();
  await pressed;
  assert.equal(h.calls.length, 1);
  assert.equal(h.button("off").disabled, true);
  assert.match(h.nodes["power-status"].textContent, /session or role changed/);
  assert.ok(h.document.events.some((event) => event.type === "console:refresh"));

  // A fast status repaint carrying the old answer is not enough. Once /api/auth/me completes
  // again and still proves the operator role, the ordinary controls come back.
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1, identityRefresh: 1 });
  assert.equal(h.button("off").disabled, true);
  h.setPower("on", { me: { user: "root", role: "admin" }, identityGeneration: 1, identityRefresh: 2 });
  assert.equal(h.button("off").disabled, false);
});

test("a refused reset shows the server reason and restores the controls", async () => {
  const h = powerHarness({ respond: () => ({ status: 503, body: { error: "not_configured", message: "RESET_PIN not set" } }) });
  await h.document.ready();
  h.setPower("on");
  const pressed = h.button("reset").listeners.click();
  await settle();
  h.accept();
  await pressed;
  assert.equal(h.calls[0][0], "/api/reset");
  assert.match(h.nodes["power-status"].textContent, /not configured/);
  assert.equal(h.nodes["power-status"].dataset.tone, "fault");
  assert.equal(h.button("reset").disabled, false);
});

test("CMOS clear needs an admin, the typed phrase and a one-time server token", async () => {
  const respond = (url, body) => url === "/api/auth/confirm"
    ? { status: 200, body: { confirm_token: "one-time", expires_in: 60 } }
    : { status: body.confirm_token === "one-time" ? 200 : 403, body: { status: "ok" } };
  const h = powerHarness({ respond });
  await h.document.ready();
  h.setPower("off");
  const cmos = h.nodes["cmos-clear-btn"];
  assert.equal(cmos.disabled, false);

  const attempt = cmos.listeners.click();
  await settle();
  assert.equal(h.nodes["confirm-text-field"].hidden, false);
  assert.equal(h.accept("clear cmos"), false, "wrong phrase keeps the confirm button disabled");
  assert.equal(h.accept("CLEAR CMOS"), true);
  await attempt;
  assert.deepEqual(h.calls.map(([url]) => url), ["/api/auth/confirm", "/api/cmos-clear"]);
  assert.deepEqual(JSON.parse(h.calls[0][1].body), { action: "cmos_clear" });
  assert.deepEqual(JSON.parse(h.calls[1][1].body), { confirm_token: "one-time" });
  assert.equal(h.nodes["power-status"].dataset.tone, "ok");

  const viewer = powerHarness({ role: "operator", respond });
  await viewer.document.ready();
  viewer.setPower("off");
  assert.equal(viewer.nodes["cmos-clear-btn"].disabled, true);
});

test("overview renders rows as text and opens the matching section", async () => {
  const tabButton = Object.assign(element("button"), { clicked: 0, click() { this.clicked++; } });
  const nodes = { "overview-status": element("dl"), "overview-updated": element(), "triage-card": element(),
                  "triage-hypothesis": element(), "triage-test": element(), "triage-uncertainty": element(),
                  "rescue-status": element(), "rescue-checks": element("dl"),
                  "attention-list": element("ul"), "attention-meta": element() };
  const document = documentDouble(nodes, { querySelector: () => tabButton });
  const context = vm.createContext({ document, Number, Array, Math, JSON, Date, String,
                                     fetch: async () => ({ ok: false, status: 503 }), setInterval() {},
                                     CustomEvent: CustomEventDouble, location: { replace() {} } });
  for (const name of ["triage_rules.js", "console_status.js", "overview.js"]) vm.runInContext(web(name), context);
  await document.ready();
  const state = { ...healthy, updatedAt: 0,
    inventory: { machines: [{ machine_id: "target-01", system: { product: "<img src=x>" } }] } };
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: state }));
  const table = nodes["overview-status"];
  assert.equal(table.children.length, 11);
  assert.match(text(table), /<img src=x>/);
  assert.match(text(nodes["attention-list"]), /Nothing needs attention.*not a health guarantee/);
  assert.equal(nodes["attention-meta"].textContent, "All clear");
  const power = table.children[1];
  assert.equal(power.dataset.tab, "control");
  power.listeners.click();
  assert.equal(tabButton.clicked, 1);
  // The same row works from the keyboard.
  assert.equal(power.attributes.role, "button");
  assert.equal(power.attributes.tabindex, "0");
  const key = (name) => ({ key: name, prevented: false, preventDefault() { this.prevented = true; } });
  const enter = key("Enter");
  power.listeners.keydown(enter);
  assert.equal(tabButton.clicked, 2);
  assert.equal(enter.prevented, true);
  power.listeners.keydown(key(" "));
  assert.equal(tabButton.clicked, 3);
  const tab = key("Tab");
  power.listeners.keydown(tab);
  assert.equal(tabButton.clicked, 3);
  assert.equal(tab.prevented, false);
  assert.match(nodes["triage-test"].textContent, /check_power_state/);
  assert.equal(nodes["rescue-status"].textContent, "Ready to validate");
  assert.equal(nodes["rescue-checks"].children.length, 4);
  assert.match(text(nodes["rescue-checks"]), /Not confirmed from a booted target/);

  // An identical status tick keeps the existing rows instead of rebuilding them.
  const firstRows = [...table.children];
  const firstCheck = nodes["rescue-checks"].children[0];
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: { ...state, updatedAt: 3000 } }));
  assert.deepEqual(table.children, firstRows);
  assert.equal(nodes["rescue-checks"].children[0], firstCheck);

  const rescue = { backend: "iscsi", status: "ready_for_validation", storageConfigured: true, bundlePresent: true };
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: { ...state,
    netdisk: { ...state.netdisk, rescue } } }));
  assert.match(text(table), /iSCSI service/);
  assert.match(text(nodes["rescue-checks"]), /iSCSI service/);
  assert.doesNotMatch(text(nodes["rescue-checks"]), /NFS/);
  assert.equal(nodes["rescue-status"].textContent, "Incomplete");
  assert.match(text(table), /Session unconfirmed/);

  function showRescue(change) {
    document.dispatchEvent(new CustomEventDouble("console:status", { detail: { ...state,
      netdisk: { rescue: { ...rescue, metadata: "valid", status: "incomplete", ...change } } } }));
    return text(nodes["rescue-checks"]);
  }
  assert.match(showRescue({ prerequisite: "service", daemonRunning: false }), /service did not answer/);
  assert.match(text(table), /service did not answer/);
  assert.match(showRescue({ prerequisite: "portal", portalMatched: false }), /only portal/);
  assert.match(showRescue({ prerequisite: "initiator_package", initiatorPackage: "unknown" }), /No open-iscsi package evidence/);
  assert.match(showRescue({ prerequisite: "session", lunExported: true, sessionConfirmed: false }),
    /Waiting for one matching rescue session/);
  const connected = showRescue({ prerequisite: "target_mount", status: "ready_for_validation",
    initiatorPackage: "present", daemonRunning: true, portalMatched: true, lunExported: true,
    initiatorMatched: true, sessionConfirmed: true, targetMountVerified: false, persistenceVerified: false });
  assert.equal(nodes["rescue-status"].textContent, "Ready to validate");
  assert.match(connected, /Confirm the work mount/);
  assert.match(connected, /No marker verified after a reboot/);
  assert.match(showRescue({ backend: "unknown", metadata: "invalid", status: "unknown", prerequisite: "metadata" }),
    /Invalid manifest/);
  assert.equal(nodes["rescue-status"].textContent, "Unavailable");
  assert.match(showRescue({ backend: "nfs", metadata: "legacy", prerequisite: "nfs_export" }), /Legacy NFS/);
  assert.doesNotMatch(text(nodes["rescue-checks"]), /iSCSI/);

  document.dispatchEvent(new CustomEventDouble("console:status", { detail: { ...state,
    bmcSensors: { sensors: [{ name: "FAN4", value: 0, unit: "RPM", status: "critical" }] },
    alerts: { running: true, updated_at_unix_ms: Date.now(), channels: ["email"],
              active: [{ id: "sensor:FAN4", since: "2026-11-17T09:00:00Z" }] } } }));
  const alert = nodes["attention-list"].children[0];
  assert.match(text(alert), /FAN4 critical.*0 RPM\. Open since 2026-11-17T09:00:00Z\./);
  assert.match(text(nodes["overview-status"]), /Monitor \| Watching/);
  assert.equal(alert.dataset.tone, "fault");
  alert.listeners.click();
  assert.equal(tabButton.clicked, 4);
  assert.equal(alert.attributes.tabindex, "0");
  alert.listeners.keydown(key("Enter"));
  assert.equal(tabButton.clicked, 5);
});

test("console alerts agree with the hub monitor's shared cases", () => {
  const { consoleAlerts } = pure("console_status.js");
  const file = path.join(__dirname, "../services/kvm-monitor/alert-cases.json");
  const { cases } = JSON.parse(fs.readFileSync(file, "utf8"));
  assert.ok(cases.length >= 12);
  for (const item of cases) {
    const got = consoleAlerts(item.state).map((alert) => [alert.id, alert.severity, alert.title, alert.detail]);
    assert.deepEqual(JSON.parse(JSON.stringify(got)), item.expected, item.name);
  }
});

test("captureEligibility reads mode, freshness and the local probe as separate evidence", () => {
  const { captureEligibility } = pure("console_status.js");
  const video = (capture_mode, capture_mode_state, frame_freshness) =>
    ({ ok: frame_freshness === "fresh", capture_mode, capture_mode_state, frame_freshness });
  const noDevice = { capture_device: false };

  // Five states, remote-only capture (the X10 has no cable to the hub, the device probe is empty by design).
  assert.equal(captureEligibility(video("remote", "configured", "fresh"), noDevice).state, "fresh");
  assert.equal(captureEligibility(video("remote", "configured", "stale"), noDevice).state, "stale");
  assert.equal(captureEligibility(video("remote", "configured", "missing"), noDevice).state, "recovering");
  assert.equal(captureEligibility(video("unknown", "missing", "missing"), noDevice).state, "unavailable");
  assert.equal(captureEligibility(null, null).state, "unknown");

  // The bug VID02 removes: remote capture with no local device must never read as absent.
  for (const freshness of ["fresh", "stale", "missing"]) {
    const got = captureEligibility(video("remote", "configured", freshness), noDevice);
    assert.equal(got.available, true, "remote capture does not need a local device");
    assert.doesNotMatch(got.detail, /No video capture device/);
  }
  // Local mode is the one place the probe is evidence.
  assert.equal(captureEligibility(video("local", "configured", "missing"), noDevice).state, "unavailable");
  assert.match(captureEligibility(video("local", "configured", "missing"), noDevice).detail, /No video capture device/);
  // Webcam is never server capture, whatever the frames do.
  assert.equal(captureEligibility(video("webcam", "configured", "fresh"), noDevice).state, "unavailable");
  assert.match(captureEligibility(video("webcam", "configured", "fresh"), noDevice).detail, /room camera/);
  // Invalid configuration is unavailable, not recovering.
  assert.equal(captureEligibility(video("hdmi", "invalid", "missing"), noDevice).state, "unavailable");
  // Pre-VID01 backends carry neither field: the probe is all they ever had.
  assert.equal(captureEligibility({ ok: false }, noDevice).state, "unavailable");
  assert.equal(captureEligibility({ ok: true }, noDevice).state, "fresh");
  assert.equal(captureEligibility({ ok: false, last_frame_age_s: 120 }, {}).state, "stale");
});

test("the no-fresh-video alert stops blaming a missing camera on remote pipelines", () => {
  const { consoleAlerts } = pure("console_status.js");
  const alertFor = (video) => consoleAlerts({
    bmcVideoSource: null,
    observation: { power: { state: "on" }, video_health: video, hardware: { capture_device: false } },
  }).find((alert) => alert.id === "video_stale");
  const remote = alertFor({ ok: false, capture_mode: "remote", capture_mode_state: "configured", frame_freshness: "missing" });
  assert.ok(remote, "power on with no frames is still a warning");
  assert.doesNotMatch(remote.detail, /No video capture device/, "the probe is not evidence in remote mode");
  const local = alertFor({ ok: false, capture_mode: "local", capture_mode_state: "configured", frame_freshness: "missing" });
  assert.match(local.detail, /No video capture device/, "in local mode the probe is evidence");
});

test("monitor status keeps polling, destination and delivery evidence separate", () => {
  const { consoleMonitorStatus } = pure("console_status.js");
  const now = 1_800_000_000_000;
  const success = { at: "2027-01-14T22:11:00Z", at_unix_ms: now - 20000, age_s: 20, ok: true,
                    results: { webhook: "ok", email: "ok" } };
  const failure = { at: "2027-01-14T22:11:20Z", at_unix_ms: now - 5000, age_s: 5, ok: false,
                    results: { webhook: "failed: URLError", email: "ok" } };
  const fresh = {
    running: true,
    enabled: true,
    updated_at_unix_ms: now - 5000,
    poll_s: 15,
    channels: ["webhook:discord", "email"],
    last_check_ok: true,
    last_poll: { at_unix_ms: now - 5000, age_s: 0, ok: true },
    last_successful_poll: { at_unix_ms: now - 5000, age_s: 0, ok: true },
    last_delivery: success,
    delivery: {
      configured: true,
      channels: ["webhook:discord", "email"],
      last_attempt: success,
      last_success: success,
      last_failure: null,
      undelivered_batches: 0,
      retry_exhausted_batches: 0,
      external_receipt: "unconfirmed",
    },
  };
  const label = (state) => consoleMonitorStatus(state, now).label;

  assert.equal(label(null), "Not running");
  assert.equal(label({ running: false }), "Not running");
  assert.equal(label(fresh), "Watching");
  const healthy = consoleMonitorStatus(fresh, now);
  assert.equal(healthy.collection, "ok");
  assert.equal(healthy.destination, "configured");
  assert.equal(healthy.delivery, "accepted");
  assert.equal(healthy.externalReceipt, "unconfirmed");
  assert.match(healthy.detail, /discord, email; checks every 15 s/);
  assert.match(healthy.detail, /Last channel acceptance 20 s ago/);
  assert.match(healthy.detail, /external receipt is unconfirmed/);
  const backlog = consoleMonitorStatus({ ...fresh,
    delivery: { ...fresh.delivery, undelivered_batches: 1 } }, now);
  assert.deepEqual([backlog.label, backlog.tone, backlog.undeliveredBatches],
                   ["Watching, retrying notifications", "warn", 1]);
  assert.match(backlog.detail, /1 notification batch waiting for retry/);

  // Version-1 state still reads through the legacy top-level delivery record.
  const legacy = { running: true, updated_at_unix_ms: now - 5000, poll_s: 15,
                   channels: ["webhook:json"], last_check_ok: true,
                   last_delivery: { at: "2027-01-14T22:11:00Z", results: { webhook: "ok" } } };
  assert.equal(label(legacy), "Watching");
  assert.equal(label({ ...legacy, last_delivery: { at: "2027-01-14T22:11:00Z",
                     results: { webhook: "failed: URLError" } } }), "Notifications failing");

  // A fresh failed delivery is a notification failure; once the state file itself
  // is old, the honest display is stale monitoring rather than either success or failure.
  const failedState = { ...fresh,
    last_delivery: failure,
    delivery: { ...fresh.delivery, last_attempt: failure, last_success: null, last_failure: failure,
                undelivered_batches: 1 } };
  const failing = consoleMonitorStatus(failedState, now);
  assert.deepEqual([failing.label, failing.tone], ["Notifications failing", "fault"]);
  assert.equal(failing.collection, "ok");
  assert.match(failing.detail, /most recent delivery attempt failed for webhook 5 s ago \(URLError\)/);
  assert.match(failing.detail, /No notification batch has been accepted yet/);
  assert.match(failing.detail, /1 notification batch waiting for retry/);
  const regressed = consoleMonitorStatus({ ...failedState,
    delivery: { ...failedState.delivery, last_success: success } }, now);
  assert.match(regressed.detail, /Last channel acceptance 20 s ago/);
  const staleFailure = consoleMonitorStatus({ ...failedState, updated_at_unix_ms: now - 10 * 60 * 1000 }, now);
  assert.deepEqual([staleFailure.label, staleFailure.tone, staleFailure.stale], ["Stopped", "warn", true]);
  assert.match(staleFailure.detail, /old healthy state file does not prove/);
  assert.equal(label({ ...fresh, updated_at_unix_ms: now - 10 * 60 * 1000 }), "Stopped");
  assert.equal(label({ ...fresh, updated_at_unix_ms: now + 60 * 1000 }), "Stopped");

  // Being configured is not delivery evidence: a quiet healthy poll remains unproven.
  const unprovenState = { ...fresh, last_delivery: null,
    delivery: { ...fresh.delivery, last_attempt: null, last_success: null, last_failure: null } };
  const unproven = consoleMonitorStatus(unprovenState, now);
  assert.deepEqual([unproven.label, unproven.tone], ["Watching, delivery unproven", "unknown"]);
  assert.match(unproven.detail, /No notification batch has been accepted yet/);
  assert.match(unproven.detail, /Healthy polling only proves collection/);

  // An unset destination is a warning even when every poll succeeds.
  const noDestination = consoleMonitorStatus({ ...fresh, channels: [],
    delivery: { ...fresh.delivery, configured: false, channels: [], last_attempt: null, last_success: null } }, now);
  assert.deepEqual([noDestination.label, noDestination.tone, noDestination.destination],
                   ["Watching, no destination", "warn", "unset"]);
  assert.match(noDestination.detail, /recorded locally but cannot be sent/);

  // Disabled and retry-exhausted recovery are their own states.
  const disabled = consoleMonitorStatus({ ...fresh, running: false, enabled: false, stopped_reason: "disabled" }, now);
  assert.deepEqual([disabled.label, disabled.running], ["Disabled", false]);
  const exhaustedSuccess = { ...success, age_s: 8, at_unix_ms: now - 8000 };
  const exhaustedRecord = { ...failure, age_s: 12, at_unix_ms: now - 12000 };
  const recovered = consoleMonitorStatus({ ...fresh, last_delivery: exhaustedSuccess,
    delivery: { ...fresh.delivery, last_attempt: exhaustedSuccess, last_success: exhaustedSuccess,
                last_failure: failure, retry_exhausted_batches: 1, last_retry_exhausted: exhaustedRecord } }, now);
  assert.deepEqual([recovered.label, recovered.tone, recovered.delivery],
                   ["Watching, delivery recovered", "warn", "recovered"]);
  assert.match(recovered.detail, /Delivery recovered; last channel acceptance 8 s ago/);
  assert.match(recovered.detail, /Last delivery failure 5 s ago/);
  assert.match(recovered.detail, /1 notification batch dropped after retry exhaustion; latest drop 12 s ago before recovery/);

  // Failed collection is not hidden by a previously working notification path.
  const badPoll = consoleMonitorStatus({ ...fresh, last_check_ok: false,
    last_successful_poll: { at_unix_ms: now - 60000, age_s: 60, ok: true } }, now);
  assert.equal(badPoll.label, "Checks failing");
  assert.match(badPoll.detail, /last successful poll 1 min ago/);
  assert.equal(consoleMonitorStatus({ ...failedState, last_check_ok: false }, now).label,
               "Checks and notifications failing");

  // A private endpoint in an old or malformed payload is never rendered verbatim.
  const sentinel = "https://private-endpoint.example/webhook/token=ops01-secret-sentinel";
  const leaky = consoleMonitorStatus({ ...fresh, channels: [sentinel],
    last_delivery: { ...failure, results: { [sentinel]: `failed: URLError ${sentinel}` } },
    delivery: { ...fresh.delivery, channels: [sentinel],
                last_attempt: { ...failure, results: { [sentinel]: `failed: URLError ${sentinel}` } },
                last_success: null, last_failure: failure } }, now);
  assert.equal(leaky.label, "Notifications failing");
  assert.doesNotMatch(leaky.detail, /private-endpoint\.example/);
  assert.doesNotMatch(leaky.detail, /ops01-secret-sentinel/);
  assert.match(leaky.detail, /configured channel/);
  assert.match(leaky.detail, /\(DeliveryError\)/);

  // A peer channel's acceptance does not answer for a channel missing from the result.
  const partialResult = { ...success, results: { webhook: "ok" } };
  const partial = consoleMonitorStatus({ ...fresh, last_delivery: partialResult,
    delivery: { ...fresh.delivery, last_attempt: partialResult, last_success: partialResult, last_failure: null } }, now);
  assert.equal(partial.delivery, "failing");
  assert.match(partial.detail, /failed for email/);
  assert.match(partial.detail, /\(NoResult\)/);
  const partialHistory = consoleMonitorStatus({ ...fresh, last_delivery: null,
    delivery: { ...fresh.delivery, last_attempt: null, last_success: partialResult, last_failure: null } }, now);
  assert.equal(partialHistory.delivery, "unproven");

  // Truthy junk in a hand-written or corrupted file is not delivery evidence.
  const malformed = consoleMonitorStatus({ ...fresh, last_delivery: "ok",
    delivery: { ...fresh.delivery, last_attempt: "ok", last_success: "ok", last_failure: "no" } }, now);
  assert.equal(malformed.delivery, "unproven");
  assert.equal(malformed.label, "Watching, delivery unproven");
});

test("attention list raises only observed problems and stays quiet otherwise", () => {
  const { consoleAlerts, consolePills, consoleControlPath } = pure("console_status.js");
  const titles = (state) => [...consoleAlerts(state).map((alert) => `${alert.severity}:${alert.title}`)];
  assert.deepEqual(titles(healthy), []);
  assert.equal(consolePills(healthy).find((pill) => pill.id === "alerts").value, "All clear");
  // Before the first poll nothing is known, which is not an alert either.
  assert.deepEqual(titles({ capabilities: { bmc: true }, bmc: undefined }), []);
  assert.equal(consoleControlPath({ capabilities: { bmc: true }, bmc: undefined }).id, "pending");

  // A powered-off target is expected to have no video.
  const noVideo = { ok: false, last_frame_age_s: 40 };
  assert.deepEqual(titles({ ...healthy, observation: { power: { state: "off" }, video_health: noVideo } }), []);
  assert.deepEqual(titles({ ...healthy, observation: { power: { state: "on" }, video_health: noVideo } }),
                   ["warn:No fresh video from the target"]);

  const sensors = [
    { name: "P2-DIMME1 Temp", value: 78, unit: "C", status: "warning" },
    { name: "CPU1 Temp", value: 54, unit: "C", status: "ok" },
    { name: "FAN4", value: 0, unit: "RPM", status: "Critical" },
  ];
  const finding = { slot_label: "P2-DIMME1", confidence: 0.8, recorded_at: "2026-11-16T10:05:00Z" };
  const busy = { ...healthy, bmcSensors: { sensors },
                 netboot: { enabled: true, controlStatus: "failed", controlError: "systemctl failed" },
                 observation: { ...healthy.observation, memory_finding: finding } };
  assert.deepEqual(titles(busy), ["fault:Netboot change failed", "fault:FAN4 critical",
                                  "fault:Memory finding at P2-DIMME1", "warn:P2-DIMME1 Temp warning"]);
  const pill = consolePills(busy).find((item) => item.id === "alerts");
  assert.deepEqual([pill.value, pill.tone], ["4 to review", "fault"]);
  // A low-confidence finding is recorded evidence, not an alarm.
  assert.deepEqual(titles({ ...healthy, observation: { ...healthy.observation,
                            memory_finding: { ...finding, confidence: 0.5 } } }), []);

  // Sensor rows are not trusted once the BMC stops answering.
  assert.deepEqual(titles({ ...healthy, bmc: null, bmcSensors: { sensors } }), ["fault:BMC unreachable"]);
  assert.deepEqual(titles({ ...healthy, bmc: { reachable: true, stale: true }, bmcSensors: { sensors } }),
                   ["warn:BMC readings are stale"]);
  assert.deepEqual(titles({ ...healthy, observation: null }), ["fault:Hub status unavailable"]);
  for (const transport of ["uart", "gadget"]) {
    assert.deepEqual(titles({ ...healthy, observation: { ...healthy.observation, input: { transport, ready: false } } }),
                     ["warn:Keyboard and mouse output unavailable"]);
  }
  const many = Array.from({ length: 8 }, (_, index) => ({ name: `FAN${index}`, value: 0, unit: "RPM", status: "critical" }));
  assert.equal(consoleAlerts({ ...healthy, bmcSensors: { sensors: many } }).length, 6);
});

test("an IPMI fleet target supplies power and a BMC warning without claiming remote control", () => {
  const { consolePills, consoleAlerts, consoleControlPath } = pure("console_status.js");
  const state = { capabilities: { bmc: false, gpio: false },
    observation: { power: { state: "unknown", source: "none" },
      video_health: { ok: false, last_frame_age_s: null }, input: { ready: false, transport: "gadget" } },
    fleet: { servers: [{ name: "x9-lab", state: "attention", power: "on", attention: ["VBAT is warning"] }] } };
  assert.equal(consolePills(state).find((pill) => pill.id === "power").value, "On");
  assert.equal(consoleControlPath(state).label, "IPMI BMC monitoring");
  assert.ok(consoleAlerts(state).some((item) => item.title === "BMC: VBAT is warning"));
});

test("the console shares frames only while its BMC canvas is showing", () => {
  const { consoleCanvas, shouldShare } = require("../web/console_frames.js");
  const canvas = { width: 1024, height: 768, kvmCompleteFrame: true };
  const frameDoc = { querySelector: (sel) => (sel === "#screen canvas" ? canvas : null) };
  const doc = (frame, hidden = false) => ({ hidden, getElementById: (id) => (id === "bmc-video" ? frame : null) });
  assert.equal(consoleCanvas(doc({ hidden: false, contentDocument: frameDoc })), canvas);
  assert.equal(shouldShare(doc({ hidden: false, contentDocument: frameDoc })), true);
  assert.equal(shouldShare(doc({ hidden: false, contentDocument: frameDoc }, true)), false);
  assert.equal(shouldShare(doc({ hidden: true, contentDocument: frameDoc })), false);
  assert.equal(shouldShare(doc(null)), false);
  const tiny = { querySelector: () => ({ width: 0, height: 0, kvmCompleteFrame: true }) };
  assert.equal(shouldShare(doc({ hidden: false, contentDocument: tiny })), false);
});

test("a canvas without a complete-frame mark is never shared, however visible", () => {
  const { consoleCanvas, shouldShare } = require("../web/console_frames.js");
  // The console page dropped the mark (or never made it): the painted image may be a
  // pre-sleep, pre-drop or pre-takeover leftover, or a screen not yet drawn at all.
  for (const mark of [false, 0, undefined]) {
    const canvas = { width: 1024, height: 768 };
    if (mark !== undefined) canvas.kvmCompleteFrame = mark;
    const frameDoc = { querySelector: (sel) => (sel === "#screen canvas" ? canvas : null) };
    const frame = { hidden: false, contentDocument: frameDoc };
    const doc = { hidden: false, getElementById: (id) => (id === "bmc-video" ? frame : null) };
    assert.equal(consoleCanvas(doc), null, `mark ${mark}`);
    assert.equal(shouldShare(doc), false, `mark ${mark}`);
  }
});

// console_frames.js loaded with a document holding one iframe whose contentDocument shows
// the harness canvas (or whatever shown is reseated to, as a reconnect would). share()
// starts an encode; inside shareWith, change() runs while it is in flight and its end
// finishes it, so the test controls exactly what the page did meanwhile.
function framesHarness(canvas) {
  let encoded = null;
  canvas.toBlob = (resolve) => { encoded = resolve; };
  const attributes = { "data-server": "x10" };
  const seat = { shown: canvas };
  const frame = { hidden: false, src: "https://kvm.lab/bmc-console.html?server=x10#1",
    getAttribute: (name) => attributes[name] ?? null,
    contentDocument: { querySelector: (sel) => (sel === "#screen canvas" ? seat.shown : null) } };
  const posted = [];
  const context = { module: { exports: {} }, Promise, encodeURIComponent, String,
    document: { hidden: false, getElementById: (id) => (id === "bmc-video" ? frame : null) },
    fetch: async (url, options) => { posted.push({ url, body: options.body }); return { status: 200 }; } };
  vm.runInNewContext(web("console_frames.js"), context);
  const { share } = context.module.exports;
  async function shareWith(change) {
    const done = share();
    change();
    encoded("jpeg");
    await done;
  }
  return { canvas, frame, attributes, posted, share, shareWith, seat };
}

test("a shared frame names its server, and is dropped if the server changed while encoding", async () => {
  const h = framesHarness({ width: 1024, height: 768, kvmCompleteFrame: true });
  const { frame, attributes, posted, shareWith } = h;
  await shareWith(() => {});
  assert.deepEqual(posted, [{ url: "/hub/api/console/frame?server=x10", body: "jpeg" }]);
  // The page switched to the X9 while the X10's frame was being encoded: nothing is sent.
  await shareWith(() => {
    attributes["data-server"] = "x9-lab";
    frame.src = "https://kvm.lab/bmc-console.html?server=x9-lab#2";
  });
  assert.equal(posted.length, 1);
  // A reload of the same server's page also drops the frame it was encoding.
  await shareWith(() => { frame.src = "https://kvm.lab/bmc-console.html?server=x9-lab#3"; });
  assert.equal(posted.length, 1);
  await shareWith(() => {});
  assert.deepEqual(posted[1], { url: "/hub/api/console/frame?server=x9-lab", body: "jpeg" });
  // kvm-bmc-video's default (an older bridge): no name, as before.
  attributes["data-server"] = "";
  await shareWith(() => {});
  assert.equal(posted[2].url, "/hub/api/console/frame");
});

test("a frame invalidated while it was being encoded is never uploaded", async () => {
  const h = framesHarness({ width: 1024, height: 768, kvmCompleteFrame: true });
  const { canvas, posted, share, shareWith } = h;
  // The encode was already in flight when the display went to sleep: nothing may be sent,
  // even though the server and the console page are unchanged.
  await shareWith(() => { canvas.kvmCompleteFrame = false; });
  assert.equal(posted.length, 0);
  // While the mark is gone (still asleep), share() does not even start an encode.
  await share();
  assert.equal(posted.length, 0);
  // A new full frame after the wake re-marks the same canvas and sharing resumes.
  canvas.kvmCompleteFrame = true;
  await shareWith(() => {});
  assert.deepEqual(posted, [{ url: "/hub/api/console/frame?server=x10", body: "jpeg" }]);
  // The same holds when the encode raced a dropped session or a takeover instead.
  await shareWith(() => { canvas.kvmCompleteFrame = false; });
  assert.equal(posted.length, 1);
});

test("a fast reconnect during the encode does not lend the old frame the new canvas's mark", async () => {
  const h = framesHarness({ width: 1024, height: 768, kvmCompleteFrame: true });
  const { canvas, posted, shareWith, seat } = h;
  // The session drops while the old canvas is being encoded, and the new session's canvas
  // is already marked when the encode ends: the encoded image is still the old session's.
  const replacement = { width: 1024, height: 768, kvmCompleteFrame: true, toBlob: (resolve) => resolve("jpeg") };
  await shareWith(() => {
    canvas.kvmCompleteFrame = false;
    seat.shown = replacement;
  });
  assert.equal(posted.length, 0);
  await shareWith(() => {});
  assert.equal(posted.length, 1, "the replacement canvas itself shares fine");
});

test("a closing console sends a copy of its last picture, and the dashboard hears of each frame", async () => {
  // app.js unloads the console right after "bmc:closing": the copy is drawn first and sent
  // whatever the frame then shows.
  let encoded = null;
  const drawn = [];
  const canvas = { width: 1024, height: 768, kvmCompleteFrame: true, toBlob: () => assert.fail("the closing page's own canvas was encoded") };
  const attributes = { "data-server": "x9-lab" };
  const frame = { hidden: false, src: "https://kvm.lab/bmc-console.html?server=x9-lab&view_only=1#3",
    getAttribute: (name) => attributes[name] ?? null,
    contentDocument: { querySelector: (sel) => (sel === "#screen canvas" ? canvas : null) } };
  const posted = [];
  const events = [];
  const document = {
    hidden: false,
    getElementById: (id) => (id === "bmc-video" ? frame : null),
    createElement: (tag) => ({ tag, getContext: () => ({ drawImage: (source) => drawn.push(source) }),
      toBlob: (resolve) => { encoded = resolve; } }),
    dispatchEvent: (event) => events.push(event),
  };
  const context = { module: { exports: {} }, Promise, encodeURIComponent, String, document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => { posted.push({ url, body: options.body }); return { ok: true, status: 200 }; } };
  vm.runInNewContext(web("console_frames.js"), context);
  const done = context.module.exports.share(true);
  assert.deepEqual(drawn, [canvas]);
  frame.src = "about:blank";  // the page goes while the copy is encoded
  attributes["data-server"] = "";
  encoded("jpeg");
  await done;
  assert.deepEqual(posted, [{ url: "/hub/api/console/frame?server=x9-lab", body: "jpeg" }]);
  assert.deepEqual(events.map((event) => [event.type, event.detail.server]), [["console:frame-shared", "x9-lab"]]);
});

test("identity polling refreshes roles and discards an older overlapping answer", async () => {
  const document = documentDouble({});
  const intervals = [];
  const authRequests = [];
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble, location: { replace() {} },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    fetch: (url) => {
      if (url === "/api/auth/me") {
        return new Promise((resolve) => authRequests.push(resolve));
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({}) });
    },
  });
  await document.ready();
  for (let i = 0; i < 10; i++) await settle();
  assert.equal(authRequests.length, 1);
  const answer = (index, role) => authRequests[index]({
    ok: true, status: 200, json: async () => ({ user: "root", role }),
  });
  answer(0, "admin");
  for (let i = 0; i < 10; i++) await settle();
  let statuses = document.events.filter((event) => event.type === "console:status");
  assert.equal(statuses.at(-1).detail.me.role, "admin");
  assert.equal(statuses.at(-1).detail.identityGeneration, 1);

  // Start two overlapping refreshes. The newer viewer answer lands first; the older admin
  // answer is successful but stale and must not overwrite it.
  const slow = intervals.find((entry) => entry.delay === 15000).handler;
  const first = slow();
  const second = slow();
  await settle();
  assert.equal(authRequests.length, 3);
  answer(2, "viewer");
  await second;
  answer(1, "admin");
  await first;
  for (let i = 0; i < 10; i++) await settle();
  statuses = document.events.filter((event) => event.type === "console:status");
  assert.equal(statuses.at(-1).detail.me.role, "viewer");
  assert.equal(statuses.at(-1).detail.identityGeneration, 2);
});

test("a failed capabilities check is retried, and BMC health is polled once it answers", async () => {
  const document = documentDouble({});
  const calls = [];
  const intervals = [];
  let capabilityAnswers = [503, 503, 200];
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble, location: { replace() {} },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    fetch: async (url) => {
      calls.push(url);
      const status = url === "/api/capabilities" ? capabilityAnswers.shift() : 200;
      const body = url === "/api/capabilities" ? { bmc: true, gpio: false } : {};
      return { ok: status === 200, status, json: async () => body };
    },
  });
  await document.ready();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(calls.filter((url) => url === "/api/capabilities").length, 2);
  assert.ok(!calls.includes("/api/bmc/health"));
  const statuses = document.events.filter((event) => event.type === "console:status");
  assert.equal(statuses.at(-1).detail.capabilities, null);

  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(calls.filter((url) => url === "/api/capabilities").length, 3);
  assert.ok(calls.includes("/api/bmc/health"));
  assert.ok(calls.includes("/api/bmc/sensors"));
  const latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.capabilities.bmc, true);

  // Known capabilities are still re-read every slow cycle (UI04): settings and profile
  // changes must reach the panels without a page reload.
  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(calls.filter((url) => url === "/api/capabilities").length, 4);
});

test("a flipped-off capability clears its evidence in the same tab, and a stale reply cannot re-enable it", async () => {
  const document = documentDouble({});
  const intervals = [];
  let bmcFlag = true;
  const pending = [];
  let holdFirst = false;
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble, location: { replace() {} },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    setTimeout: (handler) => handler(),
    window: { addEventListener() {} },
    fetch: async (url) => {
      if (url === "/api/capabilities") {
        if (holdFirst) {
          return new Promise((resolve) => pending.push(resolve));
        }
        return { ok: true, status: 200, json: async () => ({ bmc: bmcFlag, gpio: false }) };
      }
      if (url === "/api/bmc/health") return { ok: true, status: 200, json: async () => ({ reachable: true, stale: false, power: { state: "on" } }) };
      return { ok: true, status: 200, json: async () => ({}) };
    },
  });
  await document.ready();
  for (let i = 0; i < 5; i++) await settle();
  let latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.capabilities.bmc, true);
  assert.ok(latest.detail.bmc && latest.detail.bmc.reachable === true);

  // The flag flips off: BMC health evidence from the earlier configuration clears immediately,
  // and the health endpoints are no longer polled.
  bmcFlag = false;
  const healthCallsBefore = 0;
  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.capabilities.bmc, false);
  assert.equal(latest.detail.bmc, undefined);

  // A slow older reply (feature still enabled) resolving after the newer disabled answer
  // must leave the newer state unchanged.
  bmcFlag = false;
  holdFirst = true;
  const slow = intervals.find((entry) => entry.delay === 15000).handler();  // starts the held A reply
  for (let i = 0; i < 3; i++) await settle();
  holdFirst = false;
  await intervals.find((entry) => entry.delay === 15000).handler();  // B completes with bmc false
  for (let i = 0; i < 5; i++) await settle();
  // now resolve the held older reply with bmc TRUE — it is stale and must be dropped
  for (const resolve of pending.splice(0)) resolve({ ok: true, status: 200, json: async () => ({ bmc: true, gpio: false }) });
  await slow;
  for (let i = 0; i < 5; i++) await settle();
  latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.capabilities.bmc, false);
  assert.equal(latest.detail.bmc, undefined);
});

test("a committed capability flip banners instead of reloading and publishes the live flag", async () => {
  const document = documentDouble({}, { body: element("body") });
  const intervals = [];
  let bmcFlag = true;
  let reloads = 0;
  const window = { addEventListener() {} };
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble,
    location: { replace() {}, reload() { reloads += 1; } },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    window,
    fetch: async (url) => {
      if (url === "/api/capabilities") return { ok: true, status: 200, json: async () => ({ bmc: bmcFlag, gpio: false }) };
      return { ok: true, status: 200, json: async () => ({}) };
    },
  });
  await document.ready();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(reloads, 0);  // never a forced reload: unsaved-edit protection must not be fought
  assert.equal(window.kvmBmcVerified, true);
  bmcFlag = false;
  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(reloads, 0);
  assert.equal(window.kvmBmcVerified, false);  // write paths read this and refuse dead writes
  const banner = document.body.children.find((child) => child.id === "capability-flip-banner");
  assert.ok(banner, "the flip surfaces as a banner offering an explicit reload");
  assert.ok(banner.children.some((child) => child.tag === "button" && typeof child.listeners.click === "function"));
  // dismissing acknowledges this flip: later polls must not recreate the banner unchanged
  const dismiss = banner.children.filter((child) => child.tag === "button").pop();
  dismiss.listeners.click();
  const before = document.body.children.length;
  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(document.body.children.length, before);
  assert.ok(!document.body.children.some((child) => child.id === "capability-flip-banner" && !child.hidden));
});

test("a failed capability refresh keeps the setup-reachable unknown state instead of stale truth", async () => {
  const document = documentDouble({});
  const intervals = [];
  let fail = false;
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble, location: { replace() {} },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    window: { addEventListener() {} },
    fetch: async (url) => {
      if (url === "/api/capabilities") {
        if (fail) return { ok: false, status: 503, json: async () => ({}) };
        return { ok: true, status: 200, json: async () => ({ bmc: true, gpio: false }) };
      }
      if (url === "/api/bmc/health") return { ok: true, status: 200, json: async () => ({ reachable: true, stale: false }) };
      return { ok: true, status: 200, json: async () => ({}) };
    },
  });
  await document.ready();
  for (let i = 0; i < 5; i++) await settle();
  assert.equal(document.events.filter((event) => event.type === "console:status").at(-1).detail.capabilities.bmc, true);
  fail = true;
  await intervals.find((entry) => entry.delay === 15000).handler();
  for (let i = 0; i < 5; i++) await settle();
  const latest = document.events.filter((event) => event.type === "console:status").at(-1);
  // the failed read is unknown, not last-known-true: no panel may act as if BMC were verified
  assert.equal(latest.detail.capabilities, null);
  assert.equal(latest.detail.failed.capabilities, true);
  assert.equal(latest.detail.bmc, undefined);
});

test("power controls wait for the hub to say what it can do", async () => {
  const h = powerHarness({ respond: () => ({ status: 200, body: { status: "ok" } }) });
  await h.document.ready();
  h.setPower("on", { capabilities: null });
  assert.ok(["on", "off", "cycle", "reset", "pulse"].every((name) => h.button(name).disabled));
  assert.equal(h.nodes["cmos-clear-btn"].disabled, true);
  assert.match(h.nodes["power-state-note"].textContent, /Checking which power controls/);
  h.setPower("on", { capabilities: {} });
  assert.ok(["on", "off", "cycle", "reset", "pulse"].every((name) => h.button(name).disabled));
  assert.equal(h.nodes["cmos-clear-btn"].disabled, true);
  h.setPower("on", { capabilities: { bmc: false, gpio: true } });
  assert.equal(h.button("off").disabled, false);
});

test("overview vitals strip separates Hub storage from target storage, avoids redundant rows, and updates C/F live", async () => {
  const nowMs = 1_800_000_000_000;
  const nowS = nowMs / 1000;
  const storageData = new Map();
  const localStorage = {
    getItem: (key) => (storageData.has(key) ? storageData.get(key) : null),
    setItem: (key, value) => storageData.set(key, String(value)),
    removeItem: (key) => storageData.delete(key),
  };
  const nodes = {
    "overview-vitals-section": element("section"),
    "overview-vitals": element("dl"),
    "overview-status": element("dl"),
    "overview-updated": element(),
    "triage-card": element(),
    "triage-hypothesis": element(),
    "triage-test": element(),
    "triage-uncertainty": element(),
    "rescue-status": element(),
    "rescue-checks": element("dl"),
    "attention-list": element("ul"),
    "attention-meta": element(),
  };
  const document = documentDouble(nodes, { querySelector: () => null });
  const FakeDate = Object.assign(function () { return new Date(nowMs); }, { now: () => nowMs, parse: Date.parse });
  const context = vm.createContext({
    document, localStorage, Number, Array, Math, JSON, Date: FakeDate, String,
    fetch: async () => ({ ok: false, status: 503 }), setInterval() {}, addEventListener() {},
    CustomEvent: CustomEventDouble, location: { hash: "", replace() {} },
  });
  context.window = context;
  for (const name of ["ui_prefs.js", "triage_rules.js", "console_status.js", "server_vitals.js", "overview.js"]) {
    vm.runInContext(web(name), context);
  }
  await document.ready();
  const state = {
    ...healthy,
    updatedAt: nowMs,
    bmc: { reachable: true, stale: false, observed_at: new Date((nowS - 20) * 1000).toISOString(), power: { state: "on" } },
    bmcSensors: {
      sensors: [
        { name: "FakeF", value: 190, unit: "F", status: "ok" },
        { name: "<img src=x> Board", value: 47, unit: "Cel", status: "ok" },
      ],
    },
    hubStorage: {
      ok: true,
      collected_at_unix: nowS - 10,
      max_age_seconds: 300,
      capacity: { state: "ok", used_bytes: 16 * 1024 ** 3, total_bytes: 64 * 1024 ** 3 },
    },
    recovery: { monitor: {} },
  };
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: state }));
  assert.equal(nodes["overview-vitals-section"].hidden, false);
  const byId = () => Object.fromEntries(nodes["overview-vitals"].children.map((row) => [row.dataset.vital, row]));
  let rows = byId();
  assert.deepEqual(Object.keys(rows), ["cpu", "memory", "storage", "hottest", "os", "uptime", "hub-storage"]);
  // Target storage stays Not reported; Hub storage is strictly separate and labeled Hub.
  assert.match(text(rows.storage), /Not reported.*No OS agent/);
  assert.match(text(rows["hub-storage"]), /Hub storage.*Hub.*16\.0 \/ 64\.0 GiB \(25%\)/);
  // No power dot or BMC reachability row duplicated in the vitals strip.
  assert.equal(rows.power, undefined);
  assert.equal(rows.bmc, undefined);
  assert.equal(nodes["overview-status"].children.length, 11);
  // Board hottest ignores FakeF (190 F) and safely renders XSS sentinel as text.
  assert.match(text(rows.hottest), /47 °C.*<img src=x> Board/);
  assert.doesNotMatch(text(rows.hottest), /FakeF/);

  // Live toggle to Fahrenheit via uiPrefs updates Overview immediately.
  context.uiPrefs.set("tempUnit", "F");
  rows = byId();
  assert.match(text(rows.hottest), /116\.6 °F/);
  assert.doesNotMatch(text(rows.hottest), /47 °C/);

  // Stale Hub storage and multiple un-selected fleet servers hide target tiles while keeping Hub storage labeled Hub · stale.
  document.dispatchEvent(new CustomEventDouble("console:status", {
    detail: {
      capabilities: { bmc: false },
      fleet: { servers: [{ name: "x9", state: "ok" }, { name: "x10", state: "ok" }] },
      hubStorage: { ...state.hubStorage, collected_at_unix: nowS - 900 },
      updatedAt: nowMs,
    },
  }));
  rows = byId();
  assert.deepEqual(Object.keys(rows), ["hub-storage"]);
  assert.match(text(rows["hub-storage"]), /Hub · stale/);
});


test("playbook preview follows the displayed server and drops an older target reply", async () => {
  const document = documentDouble({});
  const calls = [];
  const intervals = [];
  const windowListeners = {};
  const location = { hash: "#console=lab-a", replace() {} };
  const pendingPreview = new Map();
  vm.runInNewContext(web("console_status.js"), {
    document, Number, Array, Math, JSON, Date, String, CustomEvent: CustomEventDouble, location,
    window: { addEventListener(name, handler) { windowListeners[name] = handler; } },
    setInterval: (handler, delay) => intervals.push({ handler, delay }),
    fetch: async (url) => {
      calls.push(url);
      if (url.startsWith("/hub/api/agent/playbook/preview")) {
        return { ok: true, status: 200, json: () => new Promise((resolve) => pendingPreview.set(url, resolve)) };
      }
      const body = url === "/api/capabilities" ? { bmc: false, gpio: false } : {};
      return { ok: true, status: 200, json: async () => body };
    },
  });
  await document.ready();
  for (let i = 0; i < 5; i++) await settle();
  const first = "/hub/api/agent/playbook/preview?server=lab-a";
  assert.ok(calls.includes(first));

  location.hash = "#console=lab-b";
  windowListeners.hashchange();
  for (let i = 0; i < 5; i++) await settle();
  const second = "/hub/api/agent/playbook/preview?server=lab-b";
  assert.ok(calls.includes(second));
  pendingPreview.get(first)({ next_test: { id: "read_bmc_sensors" },
    target: { server: "lab-a", endpoint_revision: "old" }, evidence_scope: ["selected-bmc"] });
  for (let i = 0; i < 5; i++) await settle();
  let latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.notEqual(latest.detail.triagePreview?.target?.server, "lab-a");

  pendingPreview.get(second)({ next_test: { id: "read_bmc_events" },
    target: { server: "lab-b", endpoint_revision: "new" }, evidence_scope: ["selected-bmc"] });
  for (let i = 0; i < 5; i++) await settle();
  latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.triagePreview?.target?.server, "lab-b");
  assert.equal(latest.detail.triagePreview?.next_test?.id, "read_bmc_events");

  location.hash = "#console";
  windowListeners.hashchange();
  for (let i = 0; i < 5; i++) await settle();
  const bare = "/hub/api/agent/playbook/preview";
  assert.ok(calls.includes(bare));
  assert.equal(document.events.filter((event) => event.type === "console:status").at(-1).detail.triagePreview, null);
  pendingPreview.get(bare)({ next_test: { id: "read_bmc_sensors" },
    target: { server: "lab-a", endpoint_revision: "legacy" }, evidence_scope: ["selected-bmc"] });
  for (let i = 0; i < 5; i++) await settle();
  latest = document.events.filter((event) => event.type === "console:status").at(-1);
  assert.equal(latest.detail.triagePreview?.target?.server, "lab-a");
});

const POWER_NAMES = ["on", "off", "cycle", "reset", "pulse", "force_off"];
const cabledTo = (machine) => ({ machine, loaded: true });
const liveBmc = { capabilities: { bmc: true, gpio: true },
  bmc: { reachable: true, stale: false, powerControl: true, power: { state: "on" } } };
const okReply = () => ({ status: 200, body: { status: "ok" } });

async function namedPower(options, state = "on", extra = {}) {
  const h = powerHarness({ respond: okReply, ...options });
  await h.document.ready();
  h.setPower(state, extra);
  return h;
}
const everyControlOff = (h) => POWER_NAMES.every((name) => h.button(name).disabled) && h.nodes["cmos-clear-btn"].disabled;

test("another server's console offers no power or CMOS action and says why", async () => {
  for (const [rack, why] of [
    [cabledTo("x10"), /cabled to x10, not x9-lab/],
    [cabledTo("@console"), /cabled to another machine, not x9-lab/],
    [cabledTo(null), /does not mark x9-lab/],
    [{ machine: null, loaded: false }, /did not load/],
    [undefined, /checks which server/],
  ]) {
    for (const extra of [{}, liveBmc]) {
      const h = await namedPower({ hash: "#console=x9-lab", rack }, "on", extra);
      assert.equal(everyControlOff(h), true, String(why));
      assert.match(h.nodes["power-state-note"].textContent, why);
      assert.equal(h.nodes["power-state"].textContent, "Unknown", "another server's power state is not shown");
      await h.button("reset").listeners.click();
      await h.nodes["cmos-clear-btn"].listeners.click();
      assert.equal(h.dialog.open, false);
      assert.equal(h.calls.length, 0);
    }
  }
});

test("the cabled server's console uses the pins only and names the server", async () => {
  const h = await namedPower({ hash: "#console=x10", rack: cabledTo("x10") }, "on", liveBmc);
  assert.equal(h.button("force_off").hidden, true, "the BMC sidecar's server cannot be known");
  const pressed = h.button("off").listeners.click();
  await settle();
  assert.equal(h.nodes["confirm-title"].textContent, "Shut down x10?");
  h.accept();
  await pressed;
  assert.deepEqual(JSON.parse(h.calls[0][1].body), { action: "off" });
  const press = h.button("pulse").listeners.click();
  await settle();
  assert.equal(h.nodes["confirm-title"].textContent, "Press the power button on x10?");
  h.accept();
  await press;

  const bmcOnly = await namedPower({ hash: "#console=x10", rack: cabledTo("x10") }, "unknown",
    { ...liveBmc, capabilities: { bmc: true } });
  assert.equal(everyControlOff(bmcOnly), true);
  assert.match(bmcOnly.nodes["power-state-note"].textContent, /cannot tell which server.*Servers page for x10/);
});

test("the plain console keeps BMC power and names the pins' server only when pins are used", async () => {
  const h = await namedPower({ hash: "#console", rack: cabledTo("x10") }, "on", liveBmc);
  const viaBmc = h.button("reset").listeners.click();
  await settle();
  assert.equal(h.nodes["confirm-title"].textContent, "Reset the target?");
  h.accept();
  await viaBmc;
  assert.deepEqual(JSON.parse(h.calls[0][1].body), { action: "reset", via: "bmc" });
  const pins = h.button("pulse").listeners.click();
  await settle();
  assert.equal(h.nodes["confirm-title"].textContent, "Press the power button on x10?");
  h.nodes["confirm-cancel"].listeners.click();
  await pins;
});

test("switching server or cabling closes an open power or CMOS confirmation", async () => {
  for (const change of [(h) => h.show("#console=x9-lab"), (h) => h.cable(cabledTo("x9-lab"))]) {
    for (const [name, state] of [["reset", "on"], ["cmos", "off"]]) {
      const h = await namedPower({ hash: "#console=x10", rack: cabledTo("x10") }, state);
      const pressed = (name === "cmos" ? h.nodes["cmos-clear-btn"] : h.button(name)).listeners.click();
      await settle();
      assert.equal(h.dialog.open, true);
      change(h);
      assert.equal(h.dialog.open, false);
      await pressed;
      assert.equal(h.calls.length, 0);
      assert.equal(everyControlOff(h), true);
    }
  }
  // A layout redraw that changes nothing leaves the dialog alone.
  const h = await namedPower({ hash: "#console=x10", rack: cabledTo("x10") });
  const pressed = h.button("reset").listeners.click();
  await settle();
  h.cable(cabledTo("x10"));
  assert.equal(h.dialog.open, true);
  h.accept();
  await pressed;
  assert.equal(h.calls.length, 1);
});

test("the server is checked again right before sending", async () => {
  // Changed with no event yet to close the dialog.
  const h = await namedPower({ hash: "#console=x10", rack: cabledTo("x10") });
  const pressed = h.button("reset").listeners.click();
  await settle();
  h.location.hash = "#console=x9-lab";
  h.accept();
  await pressed;
  assert.equal(h.calls.length, 0);

  // Switched while the CMOS grant was being issued.
  let cmos;
  cmos = await namedPower({ hash: "#console=x10", rack: cabledTo("x10"), respond: () => {
    cmos.show("#console=x9-lab");
    return { status: 200, body: { confirm_token: "t" } };
  } }, "off");
  const clearing = cmos.nodes["cmos-clear-btn"].listeners.click();
  await settle();
  cmos.accept("CLEAR CMOS");
  await clearing;
  assert.deepEqual(cmos.calls.map(([url]) => url), ["/api/auth/confirm"]);
  assert.equal(cmos.nodes["power-status"].textContent, "x10: CMOS clear not sent: the server on screen changed.");
});
