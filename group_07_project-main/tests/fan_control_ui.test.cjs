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
                   { text: "Advise only · balanced profile · fan power about 9 % of full speed", tone: "unknown" });
  const engaged = { ...advising, mode: "auto", engaged: true, bmc_mode: "optimal" };
  assert.match(fanSummary(engaged).text, /^Hub controls · balanced profile · BMC was in optimal mode/);
  assert.equal(fanSummary(engaged).tone, "ok");
  assert.equal(fanSummary({ ...advising, fault: "A fan command failed" }).tone, "fault");
  assert.match(fanSummary({ ...advising, override: "FAN4 failed" }).text, /full speed: FAN4 failed$/);
  assert.equal(fanSummary(null).text, "Fan control unavailable");

  const rows = fanZoneRows(advising);
  assert.deepEqual(rows.map((row) => [row.label, row.value, row.tone]),
                   [["CPU zone", "Would set 45 %", "ok"], ["Peripheral zone", "Would set 100 %", "warn"]]);
  assert.equal(fanZoneRows(engaged)[0].value, "45 %");
  assert.equal(fanZoneRows({ ...advising, mode: "bmc" })[0].value, "Suggests 45 %");

  assert.equal(fanModeAvailability(advising, "admin").auto.enabled, true);
  assert.match(fanModeAvailability(advising, "operator").auto.reason, /admin/);
  assert.match(fanModeAvailability({ ...advising, control_enabled: false }, "admin").auto.reason, /FAN_CONTROL=1/);
  assert.equal(fanModeAvailability(advising, "operator").advise.enabled, true);
  // kvm-web refuses a viewer's fan settings, so a viewer is offered none.
  const viewer = fanModeAvailability(advising, "viewer");
  assert.deepEqual(Object.values(viewer).map((mode) => mode.enabled), [false, false, false]);
  assert.match(viewer.bmc.reason, /operator or admin/);
  assert.match(describeFanError(403, { error: "fan_control_disabled" }), /switched off/);
  assert.equal(describeFanError(500, null), "Request failed (HTTP 500).");
  assert.match(describeFanError(409, { error: "fan_duty_unsupported", detail: "this X9 BMC does not accept manual fan duty" }),
               /can only advise: this X9 BMC/);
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
  const ids = ["fan-control", "fan-summary", "fan-mode-note", "fan-zones", "fan-warnings", "fan-decisions", "fan-profile"];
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
});

test("fan control appears once the console learns of the BMC after a failed first check", async () => {
  const nodes = Object.fromEntries(["fan-control", "fan-summary", "fan-mode-note", "fan-zones", "fan-warnings",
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
  const nodes = Object.fromEntries(["fan-control", "fan-summary", "fan-mode-note", "fan-zones", "fan-warnings",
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
