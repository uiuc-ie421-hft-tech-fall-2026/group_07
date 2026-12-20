const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/fan_control.js"), "utf8");

function pure() {
  const context = {};
  vm.runInNewContext(script, context);
  return context;
}

const advising = {
  mode: "advise", profile: "balanced", control_enabled: true, engaged: false, bmc_mode: null,
  fault: null, override: null, min_duty: 30, fan_power_pct: 9,
  controller_owner: "bmc", closed_loop_active: false, control_suppressed: false,
  owner: null, owner_matches_target: null, ownership_blocked: false,
  target_identity: { host: "bmc-one", backend: "dry-run" }, target_identity_at: null,
  restore_pending: false, restore_target: null, restore_requested_at: null, restore_confirmed_at: null,
  observed_mode: null, observed_mode_at: null,
  last_confirmed_mode: null, last_confirmed_at: null, last_confirmed_owner: null, last_confirmed_current: null,
  sample_fresh: true,
  sidecar: {
    host: "bmc-one", protocol: "redfish", backend: "dry-run", driver: null,
    reachable: true, stale: false, observed_at: "2026-11-17T12:00:00+00:00",
    last_good_sample_at: "2026-11-17T12:00:00+00:00", sample_age_s: 2, error: null,
  },
  zones: [
    { zone: 0, label: "CPU zone", duty: 45, reason: "CPU1 Temp 74 °C is 4 °C over its 70 °C target",
      hottest: { name: "CPU1 Temp", value: 74, target: 70, limit: 85 } },
    { zone: 1, label: "Peripheral zone", duty: 100, reason: "NVMe0 Temp is at 61 °C, at or over its 60 °C limit",
      hottest: { name: "NVMe0 Temp", value: 61, target: 45, limit: 60 } },
  ],
  warnings: [{ fan: "fan3", text: "FAN3 jumped between low and full speed 6 times",
               command: "ipmitool -I lanplus -H <bmc> -U <user> -E sensor thresh FAN3 lower 100 200 300" }],
  decisions: [{ at: 1800000000, kind: "duty", text: "Would set cpu zone to 45 %: CPU1 Temp 74 °C …" }],
};

test("summary, zone rows and mode availability describe the controller", () => {
  const { fanSummary, fanZoneRows, fanModeAvailability, describeFanError } = pure();
  assert.deepEqual({ ...fanSummary(advising) },
                   { text: "Advise only · balanced profile · hub not controlling · fan power about 9 % of full speed",
                     tone: "unknown" });
  const engaged = {
    ...advising, mode: "auto", engaged: true, bmc_mode: "optimal",
    controller_owner: "hub", closed_loop_active: true,
    observed_mode: "full", observed_mode_at: 1800000000,
    last_confirmed_mode: "full", last_confirmed_at: 1800000000, last_confirmed_current: true,
    zones: advising.zones.map((zone) => ({ ...zone, written: zone.duty })),
  };
  assert.match(fanSummary(engaged).text,
               /^Hub controls · balanced profile · pre-takeover mode optimal · hub closed-loop active/);
  assert.equal(fanSummary(engaged).tone, "ok");
  assert.equal(fanSummary({ ...advising, fault: "A fan command failed" }).tone, "fault");
  assert.match(fanSummary({ ...advising, override: "FAN4 failed" }).text, /full speed: FAN4 failed$/);
  assert.equal(fanSummary(null).text, "Fan control unavailable");

  const rows = fanZoneRows(advising);
  assert.deepEqual(rows.map((row) => [row.label, row.value, row.tone]),
                   [["CPU zone", "Would set 45 %", "ok"], ["Peripheral zone", "Would set 100 %", "warn"]]);
  assert.equal(fanZoneRows(engaged)[0].value, "Loop target 45 %");
  assert.match(fanZoneRows(engaged)[0].detail, /acknowledged write, not measured duty/);
  const inactive = fanZoneRows({ ...engaged, closed_loop_active: false })[0];
  assert.equal(inactive.value, "Would set 45 %");
  assert.equal(inactive.tone, "unknown");
  assert.match(inactive.detail, /closed-loop control is not currently evidenced/);
  assert.equal(fanZoneRows({ ...advising, mode: "bmc" })[0].value, "Suggests 45 %");

  assert.equal(fanModeAvailability(advising, "admin").auto.enabled, true);
  assert.match(fanModeAvailability(advising, "operator").auto.reason, /admin/);
  assert.match(fanModeAvailability({ ...advising, control_enabled: false }, "admin").auto.reason, /FAN_CONTROL=1/);
  const uncertain = { ...advising, restore_pending: true, control_suppressed: true,
    control_suppressed_reason: "a fan hand-back has not been confirmed by matching mode readback" };
  assert.equal(fanModeAvailability(uncertain, "admin").auto.enabled, false);
  assert.match(fanModeAvailability(uncertain, "admin").auto.reason, /suppressed until matching evidence/);
  assert.equal(fanModeAvailability(advising, "operator").advise.enabled, true);
  // kvm-web refuses a viewer's fan settings, so a viewer is offered none.
  const viewer = fanModeAvailability(advising, "viewer");
  assert.deepEqual(Object.values(viewer).map((mode) => mode.enabled), [false, false, false]);
  assert.match(viewer.bmc.reason, /operator or admin/);
  assert.match(describeFanError(403, { error: "fan_control_disabled" }), /switched off/);
  assert.equal(describeFanError(500, null), "Request failed (HTTP 500).");
  assert.match(describeFanError(409, { error: "fan_duty_unsupported", detail: "this X9 BMC does not accept manual fan duty" }),
               /can only advise: this X9 BMC/);
  assert.match(describeFanError(409, { error: "fan_restore_unconfirmed" }), /hand-back has not been confirmed/);
  assert.match(describeFanError(409, { error: "fan_ownership_uncertain" }), /ownership record does not match/);
});

test("evidence rows separate pending restore, fresh confirmation, stale samples and target swap", () => {
  const { fanEvidenceRows, fanModeAvailability } = pure();
  const confirmed = {
    ...advising,
    restore_target: "optimal", restore_requested_at: 1800000090, restore_confirmed_at: 1800000100,
    observed_mode: "optimal", observed_mode_at: 1800000100,
    last_confirmed_mode: "optimal", last_confirmed_at: 1800000100,
    last_confirmed_owner: { host: "bmc-one" }, last_confirmed_current: true,
  };
  let rows = fanEvidenceRows(confirmed);
  const byLabel = Object.fromEntries(rows.map((row) => [row.label, row]));
  assert.equal(rows.length, 5);
  assert.match(byLabel["Selected sidecar"].value, /BMC bmc-one/);
  assert.match(byLabel["Selected sidecar"].value, /redfish telemetry/);
  assert.match(byLabel["Selected sidecar"].detail, /last good sample 2026-11-17T12:00:00\+00:00 \(2 s old\)/);
  assert.equal(byLabel["Controller owner"].value, "BMC — hand-back confirmed");
  assert.equal(byLabel["Controller owner"].tone, "ok");
  assert.equal(byLabel.Restore.value, "confirmed — optimal");
  assert.equal(byLabel.Restore.tone, "ok");
  assert.match(byLabel["Mode readback"].value, /^optimal at /);
  assert.match(byLabel["Mode readback"].detail, /bound to this target \(BMC bmc-one\)/);
  assert.equal(byLabel["Mode readback"].tone, "ok");

  const pending = {
    ...confirmed, mode: "auto", engaged: true, bmc_mode: "optimal",
    controller_owner: "unknown", control_suppressed: true,
    control_suppressed_reason: "a fan hand-back has not been confirmed by matching mode readback",
    restore_pending: true, restore_confirmed_at: null,
    observed_mode: "full", observed_mode_at: 1800000110,
    last_confirmed_mode: "full", last_confirmed_at: 1800000000,
    owner: { host: "bmc-one", guid: "guid-one" }, owner_matches_target: true,
  };
  rows = fanEvidenceRows(pending);
  const pendingRows = Object.fromEntries(rows.map((row) => [row.label, row]));
  assert.equal(pendingRows["Controller owner"].value, "Unknown");
  assert.match(pendingRows["Controller owner"].detail, /suppressed/);
  assert.equal(pendingRows.Restore.value, "pending — optimal");
  assert.equal(pendingRows.Restore.tone, "warn");
  assert.match(pendingRows.Restore.detail, /write attempt is not confirmation/);
  assert.match(pendingRows["Mode readback"].value, /^full at /);
  assert.equal(pendingRows["Mode readback"].tone, "warn");
  assert.match(pendingRows["Mode readback"].detail, /does not confirm the pending hand-back/);
  assert.match(pendingRows["Ownership record"].value, /GUID guid-one/);
  assert.equal(fanModeAvailability(pending, "admin").auto.enabled, false);

  const stale = {
    ...confirmed,
    sidecar: { ...confirmed.sidecar, stale: true, sample_age_s: 9, error: "BMC telemetry unavailable" },
  };
  rows = fanEvidenceRows(stale);
  const sample = rows.find((row) => row.label === "Selected sidecar");
  assert.equal(sample.tone, "warn");
  assert.match(sample.detail, /last good sample .* \(9 s old\).*stale.*BMC telemetry unavailable/);

  const swapped = {
    ...confirmed,
    last_confirmed_current: false,
    sidecar: { ...confirmed.sidecar, host: "bmc-two" },
    target_identity: { host: "bmc-two", backend: "dry-run" },
  };
  rows = fanEvidenceRows(swapped);
  const swappedRows = Object.fromEntries(rows.map((row) => [row.label, row]));
  assert.match(swappedRows["Selected sidecar"].value, /BMC bmc-two/);
  assert.notEqual(swappedRows["Controller owner"].value, "BMC — hand-back confirmed");
  assert.equal(swappedRows["Mode readback"].tone, "warn");
  assert.match(swappedRows["Mode readback"].detail, /former or unbound target \(BMC bmc-one\), not this sidecar/);
});

test("the tuning view lists the reasons and says who may propose", () => {
  const { tuningView } = pure();
  const machine = { target: "x10", manufacturer: "Supermicro", board: "X10DRU-i+", serial: "ZM1", guid: "10-aa",
    host: "10.0.0.10" };
  const data = { mode_enabled: true, machine, suggestion: { status: "change", reasons: ["CPU reached its 85 °C limit"],
    warnings: ["In advise mode the temperatures follow the BMC"], changes: { targets: { cpu: 65 } } } };
  const view = tuningView(data, "operator");
  assert.deepEqual([...view.lines], ["For x10 (Supermicro X10DRU-i+, GUID 10-aa, BMC 10.0.0.10)",
    "CPU reached its 85 °C limit", "Note: In advise mode the temperatures follow the BMC"]);
  assert.equal(view.propose, true);
  // Without a confirmed server nothing is proposed.
  const unknown = tuningView({ ...data, machine: null, machine_error: "its BMC reports neither" }, "admin");
  assert.equal(unknown.lines[0], "Server not confirmed: its BMC reports neither");
  assert.equal(unknown.propose, false);
  assert.match(unknown.reason, /cannot tell which server/);
  assert.equal(view.toggle, false);
  assert.equal(tuningView(data, "viewer").propose, false);
  assert.match(tuningView({ ...data, mode_enabled: false }, "operator").reason, /an admin can allow it/);
  assert.equal(tuningView({ ...data, mode_enabled: false }, "admin").toggle, true);
  assert.equal(tuningView({ ...data, suggestion: { ...data.suggestion, status: "no_change" } }, "admin").reason,
               "Nothing to propose.");
  assert.deepEqual([...tuningView(null, "admin").lines], ["No suggestion available."]);
});

async function harness({ bmc = true, role = "admin", state = advising, postReply } = {}) {
  const ids = ["fan-control", "fan-summary", "fan-mode-note", "fan-evidence", "fan-zones", "fan-warnings", "fan-decisions", "fan-profile"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["fan-control"].hidden = true;
  const buttons = ["bmc", "advise", "auto"].map((mode) => Object.assign(element("button"), { dataset: { fanMode: mode } }));
  const posts = [];
  const document = documentDouble(nodes, { querySelectorAll: () => buttons });
  const replies = { "/api/capabilities": { bmc }, "/api/auth/me": { role }, "/api/bmc/fans": state };
  vm.runInNewContext(script, {
    document, setInterval() {}, setTimeout() {}, confirm: () => true,
    fetch: async (url, options = {}) => {
      if (options.method === "POST") {
        posts.push(JSON.parse(options.body));
        const reply = postReply || { status: 200, body: { ...state, ...JSON.parse(options.body) } };
        return { ok: reply.status === 200, status: reply.status, json: async () => reply.body };
      }
      const value = replies[url];
      return value === undefined ? { ok: false, status: 503 } : { ok: true, json: async () => value };
    },
  });
  await document.ready();
  await settle();
  return { nodes, buttons, posts };
}

test("fan control stays hidden without a verified BMC", async () => {
  const h = await harness({ bmc: false });
  assert.equal(h.nodes["fan-control"].hidden, true);
});

test("fan control renders zones, warnings and decisions as text", async () => {
  const h = await harness();
  assert.equal(h.nodes["fan-control"].hidden, false);
  assert.match(h.nodes["fan-summary"].textContent, /Advise only/);
  assert.equal(h.nodes["fan-evidence"].children.length, 5);
  assert.match(text(h.nodes["fan-evidence"].children[0]), /Selected sidecar .*BMC bmc-one .*last good sample/);
  assert.match(text(h.nodes["fan-evidence"].children[1]), /Controller owner .*BMC \/ not the hub/);
  assert.match(text(h.nodes["fan-evidence"].children[3]), /Restore .*no hand-back pending/);
  assert.match(text(h.nodes["fan-zones"].children[0]), /CPU zone .*Would set 45 %.*4 °C over/);
  assert.equal(h.nodes["fan-zones"].children[1].dataset.tone, "warn");
  assert.match(text(h.nodes["fan-warnings"].children[0]), /FAN3 jumped.*sensor thresh FAN3/);
  assert.match(text(h.nodes["fan-decisions"].children[0]), /Would set cpu zone/);
  assert.equal(h.buttons[1].attributes["aria-pressed"], "true");
  assert.equal(h.buttons[2].disabled, false);
  assert.equal(h.nodes["fan-profile"].value, "balanced");
});

test("operators cannot pick hub control; admins confirm and the change is posted", async () => {
  const operator = await harness({ role: "operator" });
  assert.equal(operator.buttons[2].disabled, true);
  assert.match(operator.nodes["fan-mode-note"].textContent, /Only an admin/);
  operator.nodes["fan-profile"].value = "quiet";
  operator.nodes["fan-profile"].listeners.change();
  await settle();
  assert.deepEqual(operator.posts, [{ profile: "quiet" }]);

  const admin = await harness();
  await admin.buttons[2].listeners.click();
  await settle();
  assert.deepEqual(admin.posts, [{ mode: "auto" }]);
  assert.equal(admin.buttons[2].attributes["aria-pressed"], "true");
  admin.nodes["fan-profile"].value = "quiet";
  admin.nodes["fan-profile"].listeners.change();
  await settle();
  assert.deepEqual(admin.posts[1], { profile: "quiet" });
});

test("a refused change is explained", async () => {
  const h = await harness({ postReply: { status: 403, body: { error: "fan_control_disabled" } } });
  await h.buttons[0].listeners.click();
  await settle();
  assert.match(h.nodes["fan-summary"].textContent, /switched off in the hub's BMC configuration/);
  assert.equal(h.nodes["fan-summary"].dataset.tone, "fault");

  const pending = await harness({ postReply: { status: 409, body: { error: "fan_restore_unconfirmed" } } });
  await pending.buttons[0].listeners.click();
  await settle();
  assert.match(pending.nodes["fan-summary"].textContent, /previous fan hand-back has not been confirmed/);
});

test("fan control appears once the console learns of the BMC after a failed first check", async () => {
  const nodes = Object.fromEntries(["fan-control", "fan-summary", "fan-mode-note", "fan-evidence", "fan-zones", "fan-warnings",
    "fan-decisions", "fan-profile"].map((id) => [id, element()]));
  nodes["fan-control"].hidden = true;
  const buttons = ["bmc", "advise", "auto"].map((mode) => Object.assign(element("button"), { dataset: { fanMode: mode } }));
  // The page script waits for a console status after the failed check, so start it without awaiting it.
  const document = documentDouble(nodes, { querySelectorAll: () => buttons,
    async ready() { for (const handler of this.listeners.DOMContentLoaded || []) handler(); } });
  const replies = { "/api/auth/me": { role: "admin" }, "/api/bmc/fans": advising };
  vm.runInNewContext(script, {
    document, setInterval() {}, setTimeout() {}, confirm: () => true,
    fetch: async (url) => {
      const value = replies[url];
      return value === undefined ? { ok: false, status: 502 } : { ok: true, json: async () => value };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["fan-control"].hidden, true);
  document.dispatchEvent({ type: "console:status", detail: { capabilities: null } });
  await settle();
  assert.equal(nodes["fan-control"].hidden, true);
  document.dispatchEvent({ type: "console:status", detail: { capabilities: { bmc: true } } });
  for (let i = 0; i < 3; i++) await settle();
  assert.equal(nodes["fan-control"].hidden, false);
  assert.match(nodes["fan-summary"].textContent, /Advise only/);
});

test("a poll that started before a mode change cannot bring the old mode back", async () => {
  const nodes = Object.fromEntries(["fan-control", "fan-summary", "fan-mode-note", "fan-evidence", "fan-zones", "fan-warnings",
    "fan-decisions", "fan-profile"].map((id) => [id, element()]));
  const buttons = ["bmc", "advise", "auto"].map((mode) => Object.assign(element("button"), { dataset: { fanMode: mode } }));
  const document = documentDouble(nodes, { querySelectorAll: () => buttons });
  const held = [];
  let poll = null;
  let holdPolls = false;
  const posts = [];
  vm.runInNewContext(script, {
    document, setTimeout() {}, confirm: () => true,
    setInterval(handler) { poll = handler; },
    fetch: async (url, options = {}) => {
      if (options.method === "POST") {
        posts.push(JSON.parse(options.body));
        return { ok: true, status: 200, json: async () => ({ ...advising, mode: "bmc" }) };
      }
      const value = { "/api/capabilities": { bmc: true }, "/api/auth/me": { role: "admin" }, "/api/bmc/fans": advising }[url];
      const reply = { ok: true, json: async () => value };
      if (url === "/api/bmc/fans" && holdPolls) return new Promise((resolve) => held.push(() => resolve(reply)));
      return reply;
    },
  });
  await document.ready();
  await settle();
  assert.equal(buttons[1].attributes["aria-pressed"], "true");

  holdPolls = true;
  poll();  // the 5 s poll is in flight with the old (advise) state
  await settle();
  assert.equal(held.length, 1);
  await buttons[0].listeners.click();  // operator hands the fans back to the BMC
  await settle();
  assert.equal(buttons[0].attributes["aria-pressed"], "true");
  held.shift()();  // the old poll answers late
  await settle();
  await settle();
  assert.equal(buttons[0].attributes["aria-pressed"], "true");
  assert.equal(buttons[1].attributes["aria-pressed"], "false");
  // Clicking the new mode again does nothing; it is already selected.
  await buttons[0].listeners.click();
  await settle();
  assert.equal(posts.length, 1);
});

test("fan labels annotate warnings and override summary while keeping raw identifiers and commands", async () => {
  const { formatFanWarningText, fanSummary } = pure();
  const warning = advising.warnings[0];
  assert.equal(formatFanWarningText(warning, {}), warning.text);
  assert.equal(
    formatFanWarningText(warning, { FAN3: "Rear exhaust" }),
    "Rear exhaust (FAN3) — FAN3 jumped between low and full speed 6 times",
  );
  assert.match(
    fanSummary({ ...advising, override: "FAN4 failed" }, { fan4: "Drive bay" }).text,
    /full speed: Drive bay \(FAN4\) — FAN4 failed$/,
  );

  // Live update through bmc:fan-labels keeps warning command verbatim and renders text safely.
  const nodes = Object.fromEntries(["fan-control", "fan-summary", "fan-mode-note", "fan-evidence", "fan-zones",
    "fan-warnings", "fan-decisions", "fan-profile"].map((id) => [id, element()]));
  const buttons = ["bmc", "advise", "auto"].map((mode) => Object.assign(element("button"), { dataset: { fanMode: mode } }));
  const document = documentDouble(nodes, { querySelectorAll: () => buttons });
  const replies = {
    "/api/capabilities": { bmc: true },
    "/api/auth/me": { role: "viewer" },
    "/api/bmc/fans": advising,
    "/hub/api/fan-labels?server=%40bmc": { server: "@bmc", labels: { FAN3: "<script>alert(1)</script>" } },
  };
  vm.runInNewContext(script, {
    document, setInterval() {}, setTimeout() {}, confirm: () => true,
    fetch: async (url) => ({ ok: replies[url] !== undefined, status: 200, json: async () => replies[url] }),
  });
  await document.ready();
  await settle();
  await settle();
  assert.match(text(nodes["fan-warnings"].children[0]), /<script>alert\(1\)<\/script> \(FAN3\) — FAN3 jumped/);
  assert.match(text(nodes["fan-warnings"].children[0]), /sensor thresh FAN3 lower 100 200 300/);

  document.dispatchEvent({ type: "bmc:fan-labels", detail: { server: "@bmc", labels: { FAN3: "Rear exhaust" } } });
  assert.match(text(nodes["fan-warnings"].children[0]), /Rear exhaust \(FAN3\) — FAN3 jumped/);
  document.dispatchEvent({ type: "bmc:fan-labels", detail: { server: "@bmc", labels: {} } });
  assert.match(text(nodes["fan-warnings"].children[0]), /^FAN3 jumped/);
});
