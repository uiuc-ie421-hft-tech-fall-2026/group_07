const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/bmc_monitoring.js"), "utf8");

async function harness(enabled, overrides = {}, documentExtra = {}) {
  const tab = { hidden: true };
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"),
                  "bmc-dimm-temps": element("ul"), "bmc-events": element("ul") };
  const calls = [];
  const document = documentDouble(nodes, { querySelector: () => tab, ...documentExtra });
  const values = {
    "/api/capabilities": { bmc: enabled },
    "/api/bmc/health": { reachable: true, stale: false, observed_at: "2026-11-15T12:00:00Z", power: { state: "on" } },
    "/api/bmc/sensors": { sensors: [
      { name: "Inlet", value: 24.1, unit: "C", status: "ok" },
      { name: "FAN4", value: 0, unit: "RPM", status: "Critical" },
      { name: "PS1 Status", value: null, status: "ok" },
    ] },
    "/api/bmc/events": { events: [{ ts: "2026-11-15T12:00:00Z", severity: "warning", message: "<img src=x>" }] },
    ...overrides,
  };
  vm.runInNewContext(script, {
    document, setInterval() {},
    fetch: async (url, options) => {
      calls.push([url, options]);
      const value = values[url];
      return value === undefined ? { ok: false, status: 503 } : { ok: true, json: async () => value };
    },
  });
  await document.ready();
  await settle();
  return { tab, health: nodes["bmc-health"], sensors: nodes["bmc-sensors"],
           dimms: nodes["bmc-dimm-temps"], events: nodes["bmc-events"], calls, document };
}

test("BMC view stays hidden when capability is off", async () => {
  const h = await harness(false, { "/hub/api/fleet": { servers: [] } });
  assert.equal(h.tab.hidden, true);
  assert.deepEqual(h.calls.map(([url]) => url), ["/api/capabilities", "/hub/api/fleet"]);
});

test("BMC view reads an IPMI target through the hub when Redfish is unavailable", async () => {
  const now = Date.now() / 1000;
  const h = await harness(false, {
    "/hub/api/fleet": { servers: [{ name: "x9-lab", state: "attention", power: "on",
      checked_epoch: now, checked: "2026-12-06T17:00:00-0600" }] },
    "/hub/api/bmc/x9-lab/sensors": { sensors: [{ name: "VBAT", value: 2.928, unit: "Volts", status: "warning" }] },
    "/hub/api/bmc/x9-lab/events": { events: [{ date: "12/06/26", time: "17:00", sensor: "VBAT",
      event: "Lower Non-critical going low" }] },
  });
  assert.equal(h.tab.hidden, false);
  assert.match(h.health.textContent, /reachable.*power on/);
  assert.match(text(h.sensors.children[0]), /VBAT.*2.928 Volts.*warning/);
  assert.match(text(h.events.children[0]), /VBAT.*Lower Non-critical going low/);
});

test("BMC view renders cached readings and events as text", async () => {
  const h = await harness(true);
  assert.equal(h.tab.hidden, false);
  assert.match(h.health.textContent, /reachable.*current/);
  assert.equal(h.health.dataset.tone, "ok");
  assert.match(text(h.sensors.children[0]), /Inlet.*24.1 C.*ok/);
  assert.equal(h.sensors.children[0].dataset.tone, "ok");
  assert.equal(h.sensors.children[1].dataset.tone, "fault");
  assert.match(text(h.sensors.children[1]), /0 RPM/);
  assert.doesNotMatch(text(h.sensors.children[2]), /null|undefined/);
  assert.match(text(h.events.children[0]), /<img src=x>/);
  assert.equal(h.events.children[0].dataset.tone, "warn");
  assert.ok(h.calls.every(([, options]) => options.credentials === "same-origin"));
  assert.match(text(h.dimms), /No individual DIMM temperature sensors/);
});

test("DIMM temperatures show only named slot readings, hottest first", async () => {
  const h = await harness(true, { "/api/bmc/sensors": { sensors: [
    { name: "Inlet", value: 24, unit: "C", status: "ok" },
    { name: "DIMM Temp", value: 70, unit: "C", status: "warning" },
    { name: "DIMM_A2 Temp", value: 48, unit: "C", status: "warning" },
    { name: "P2-DIMME1", value: 55, unit: "Celsius", status: "critical" },
    { name: "Memory Temperature", locator: "CPU0_DIMM_A1", value: 51, unit: "Cel", status: "ok" },
    { name: "Memory Temperature", locator: "Memory", value: 68, unit: "Cel", status: "ok" },
    { name: "DIMM_B1", value: 44, unit: "Volts", status: "ok" },
  ] } });
  assert.equal(h.dimms.children.length, 3);
  assert.match(text(h.dimms.children[0]), /P2-DIMME1.*55 Celsius.*critical/);
  assert.equal(h.dimms.children[0].dataset.tone, "fault");
  assert.match(text(h.dimms.children[1]), /CPU0_DIMM_A1.*Memory Temperature.*51 Cel.*ok/);
  assert.match(text(h.dimms.children[2]), /DIMM_A2 Temp.*48 C.*warning/);
  assert.equal(h.dimms.children[2].dataset.tone, "warn");
  assert.equal(h.sensors.children.length, 7);
});

test("DIMM attribution keeps similar slots distinct under reordering and hides absent or chassis sensors", async () => {
  const dimmA1 = { id: "dimm-a1", name: "Memory Temperature", locator: "CPU0_DIMM_A1",
                   value: 47, unit: "Cel", status: "ok" };
  const dimmA10 = { id: "dimm-a10", name: "Memory Temperature", locator: "CPU0_DIMM_A10",
                    value: 53, unit: "Cel", status: "warning" };
  const absentB1 = { id: "dimm-b1", name: "Memory Temperature", locator: "CPU0_DIMM_B1",
                     value: null, unit: "Cel", status: "unknown" };
  const boardTemp = { id: "chassis-temp", name: "System Board Temp", locator: "Chassis",
                      value: 38, unit: "Cel", status: "ok" };
  for (const sensors of [[dimmA1, dimmA10, absentB1, boardTemp], [boardTemp, absentB1, dimmA10, dimmA1]]) {
    const h = await harness(true, { "/api/bmc/sensors": { sensors } });
    assert.match(h.health.textContent, /current.*observed 2026-11-15T12:00:00Z/);
    assert.equal(h.dimms.children.length, 2);
    assert.match(text(h.dimms.children[0]), /CPU0_DIMM_A10 · Memory Temperature.*53 Cel.*warning/);
    assert.equal(h.dimms.children[0].dataset.tone, "warn");
    assert.match(text(h.dimms.children[1]), /CPU0_DIMM_A1 · Memory Temperature.*47 Cel.*ok/);
    assert.equal(h.dimms.children[1].dataset.tone, "ok");
    assert.equal(h.sensors.children.length, 4);
    const absentRow = h.sensors.children.find((row) => text(row).includes("—"));
    assert.ok(absentRow);
    assert.doesNotMatch(text(absentRow), /null|undefined/);
  }

  // Chassis-only readings never create DIMM entries.
  const chassisOnly = await harness(true, { "/api/bmc/sensors": { sensors: [
    boardTemp, { id: "inlet", name: "Inlet Temp", locator: "Chassis", value: 24, unit: "Cel", status: "ok" },
  ] } });
  assert.equal(chassisOnly.dimms.children.length, 1);
  assert.match(text(chassisOnly.dimms), /No individual DIMM temperature sensors/);
});

test("DIMM attribution drops guesswork when locator mapping is removed", async () => {
  const h = await harness(true, { "/api/bmc/sensors": { sensors: [
    { id: "dimm-a1", name: "Memory Temperature", locator: "Memory", value: 47, unit: "Cel", status: "ok" },
    { id: "dimm-a10", name: "Memory Temperature", locator: null, value: 53, unit: "Cel", status: "warning" },
    { id: "chassis-temp", name: "System Board Temp", locator: "Chassis", value: 38, unit: "Cel", status: "ok" },
  ] } });
  assert.equal(h.dimms.children.length, 1);
  assert.match(text(h.dimms), /No individual DIMM temperature sensors/);
  assert.equal(h.sensors.children.length, 3);
});

test("DIMM view surfaces stale health and tolerates duplicate and unparseable sensors", async () => {
  const h = await harness(true, {
    "/api/bmc/health": { reachable: true, stale: true, observed_at: "2026-11-15T12:00:00Z", power: { state: "on" } },
    "/api/bmc/sensors": { sensors: [
      { id: "dimm-a1-a", name: "Memory Temperature", locator: "CPU0_DIMM_A1", value: 47, unit: "Cel", status: "ok" },
      { id: "dimm-a1-b", name: "Memory Temperature", locator: "CPU0_DIMM_A1", value: 52, unit: "Cel", status: "warning" },
      { id: "bad-str", name: "Memory Temperature", locator: "CPU0_DIMM_A2", value: "46 C", unit: "Cel", status: "ok" },
      { id: "bad-nan", name: "Memory Temperature", locator: "CPU0_DIMM_A3", value: Number.NaN, unit: "Cel", status: "ok" },
      { id: "bad-inf", name: "Memory Temperature", locator: "CPU0_DIMM_A4", value: Number.POSITIVE_INFINITY, unit: "Cel", status: "ok" },
      { id: "bad-bool", name: "Memory Temperature", locator: "CPU0_DIMM_A5", value: true, unit: "Cel", status: "ok" },
      { id: "bad-unit", name: "Memory Temperature", locator: "CPU0_DIMM_A6", value: 49, unit: "F", status: "ok" },
      null,
    ] },
  });
  assert.match(h.health.textContent, /reachable.*stale.*observed 2026-11-15T12:00:00Z/);
  assert.equal(h.health.dataset.tone, "warn");
  assert.equal(h.dimms.children.length, 2);
  assert.match(text(h.dimms.children[0]), /CPU0_DIMM_A1 · Memory Temperature.*52 Cel.*warning.*stale/);
  assert.match(text(h.dimms.children[1]), /CPU0_DIMM_A1 · Memory Temperature.*47 Cel.*ok.*stale/);
  assert.equal(h.dimms.children[0].dataset.stale, "true");
  assert.equal(h.sensors.children[0].dataset.stale, "true");
  assert.equal(h.sensors.children.length, 8);
});

test("absent sensors render unavailable and exclude bogus DIMM readings", async () => {
  const h = await harness(true, { "/api/bmc/sensors": { sensors: [
    { id: "dimm-a1", name: "Memory Temperature", locator: "CPU0_DIMM_A1", value: 47, unit: "Cel", status: "ok" },
    { id: "dimm-b1", name: "Memory Temperature", locator: "CPU0_DIMM_B1", value: null, unit: "Cel", status: "unknown", state: "absent" },
    { id: "dimm-b2", name: "Memory Temperature", locator: "CPU0_DIMM_B2", value: 99, unit: "Cel", status: "unknown", state: "absent" },
    { id: "exhaust", name: "Exhaust", value: 30, unit: "Cel", status: "unavailable" },
    { name: "PS1 Status", value: null, status: "ok" },
  ] } });
  assert.equal(h.dimms.children.length, 1);
  assert.match(text(h.dimms.children[0]), /CPU0_DIMM_A1 · Memory Temperature.*47 Cel.*ok/);
  assert.equal(text(h.sensors.children[1]), "Memory Temperature | unavailable | absent");
  assert.equal(h.sensors.children[1].dataset.tone, "unknown");
  assert.equal(text(h.sensors.children[2]), "Memory Temperature | unavailable | absent");
  assert.equal(text(h.sensors.children[3]), "Exhaust | unavailable | unavailable");
  assert.equal(text(h.sensors.children[4]), "PS1 Status | — | ok");
});

test("per-row stale badge turns on when health.stale is true and clears when false", async () => {
  const tab = { hidden: false };
  const panel = { hidden: false };
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"),
                  "bmc-dimm-temps": element("ul"), "bmc-events": element("ul") };
  const document = documentDouble(nodes, {
    querySelector: (selector) => selector.includes("data-panel-tab") ? panel : tab,
  });
  let tick;
  const healthReply = { reachable: true, stale: false, observed_at: "2026-11-15T12:00:00Z", power: { state: "on" } };
  const sensorsReply = { sensors: [
    { id: "dimm-a1", name: "Memory Temperature", locator: "CPU0_DIMM_A1", value: 47, unit: "Cel", status: "ok" },
    { id: "fan1", name: "FAN1", value: 1800, unit: "RPM", status: "ok" },
  ] };
  vm.runInNewContext(script, {
    document, CustomEvent: CustomEventDouble,
    setInterval: (handler) => { tick = handler; },
    fetch: async (url) => {
      const values = {
        "/api/capabilities": { bmc: true },
        "/api/bmc/health": healthReply,
        "/api/bmc/sensors": sensorsReply,
        "/api/bmc/events": { events: [] },
        "/api/bmc/history": { interval_s: 30, series: [] },
        "/hub/api/fan-labels?server=%40bmc": { server: "@bmc", labels: { FAN1: "Front intake" }, can_edit: false },
      };
      return { ok: true, json: async () => values[url] };
    },
  });
  await document.ready();
  await settle();

  assert.equal(nodes["bmc-dimm-temps"].children[0].dataset.stale, undefined);
  assert.equal(nodes["bmc-sensors"].children[1].dataset.stale, undefined);
  assert.doesNotMatch(text(nodes["bmc-dimm-temps"].children[0]), /stale/i);
  assert.equal(text(nodes["bmc-sensors"].children[1]), "Front intake (FAN1) | 1800 RPM | ok");

  // Same sensors become stale: both lists mark every row stale while keeping #108 fan labels.
  healthReply.stale = true;
  tick();
  await settle();
  assert.equal(nodes["bmc-dimm-temps"].children[0].dataset.stale, "true");
  assert.equal(nodes["bmc-sensors"].children[0].dataset.stale, "true");
  assert.equal(nodes["bmc-sensors"].children[1].dataset.stale, "true");
  assert.match(text(nodes["bmc-dimm-temps"].children[0]), /CPU0_DIMM_A1.*47 Cel.*ok.*stale/);
  assert.equal(text(nodes["bmc-sensors"].children[1]), "Front intake (FAN1) | 1800 RPM | ok | stale");
  const staleBadge = nodes["bmc-sensors"].children[1].children[3].children[1];
  assert.equal(staleBadge.className, "sensor-stale");
  assert.equal(staleBadge.getAttribute("aria-label"), "stale reading");

  // Fresh poll with identical sensors clears the per-row stale marker.
  healthReply.stale = false;
  tick();
  await settle();
  assert.equal(nodes["bmc-dimm-temps"].children[0].dataset.stale, undefined);
  assert.equal(nodes["bmc-sensors"].children[0].dataset.stale, undefined);
  assert.equal(nodes["bmc-sensors"].children[1].dataset.stale, undefined);
  assert.doesNotMatch(text(nodes["bmc-dimm-temps"].children[0]), /stale/i);
  assert.equal(text(nodes["bmc-sensors"].children[1]), "Front intake (FAN1) | 1800 RPM | ok");
  assert.equal(nodes["bmc-sensors"].children[1].children[3].children.length, 0);
});

test("sensor trends draw from history, skip gaps and tolerate missing history", async () => {
  const context = vm.createContext({ Number, Math, Array });
  vm.runInContext(script, context);
  const { sparklinePoints, trendSummary } = context;
  assert.equal(sparklinePoints([10, 20, 30], 72, 18), "0.0,17.0 36.0,9.0 72.0,1.0");
  assert.equal(sparklinePoints([5, null, 5], 72, 18), "0.0,9.0 72.0,9.0");   // flat: through the middle
  assert.equal(sparklinePoints([7], 72, 18), "");
  assert.equal(sparklinePoints([null, 3, null], 72, 18), "");
  assert.equal(sparklinePoints(undefined, 72, 18), "");
  assert.equal(trendSummary({ unit: "C", values: [41, null, 78, 60] }, 30), "41–78 C over 2 min");
  assert.equal(trendSummary({ values: [1] }, 30), "");

  // With history the row gains an SVG trend; without it the row still renders.
  const svgNodes = [];
  const history = { interval_s: 30, times: [1, 2, 3],
                    series: [{ id: "inlet", name: "Inlet", unit: "C", values: [22, 23, 24.1] }] };
  const h = await harness(true, {
    "/api/bmc/sensors": { sensors: [{ id: "inlet", name: "Inlet", value: 24.1, unit: "C", status: "ok" },
                                    { id: "fan1", name: "FAN1", value: 4200, unit: "RPM", status: "ok" }] },
    "/api/bmc/history": history,
  }, { createElementNS: (_namespace, tag) => { const node = element(tag); svgNodes.push(node); return node; } });
  const inlet = h.sensors.children[0];
  assert.equal(inlet.children[1].tag, "svg");
  assert.equal(inlet.children[1].attributes["aria-label"], "22–24.1 C over 1 min");
  assert.equal(svgNodes.find((node) => node.tag === "polyline").attributes.points, "0.0,17.0 36.0,9.4 72.0,1.0");
  assert.equal(h.sensors.children[1].children[1].tag, "span");   // no history for this sensor
  assert.match(text(h.sensors.children[1]), /FAN1.*4200 RPM/);
});

test("BMC view reports an unreachable sidecar instead of stale rows", async () => {
  const h = await harness(true, { "/api/bmc/sensors": undefined });
  assert.match(h.health.textContent, /unavailable.*503/);
  assert.equal(h.health.dataset.tone, "fault");
  assert.equal(h.sensors.children.length, 0);
  assert.equal(h.events.children.length, 0);
});

test("BMC view polls only while its tab is shown and leaves unchanged lists alone", async () => {
  const tab = { hidden: true };
  const panel = { hidden: true };
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"), "bmc-events": element("ul") };
  const document = documentDouble(nodes, {
    querySelector: (selector) => selector.includes("data-panel-tab") ? panel : tab,
  });
  const calls = [];
  let tick;
  let now = 1000000;
  const values = {
    "/api/capabilities": { bmc: true },
    "/api/bmc/health": { reachable: true, stale: false, observed_at: "2026-11-15T12:00:00Z" },
    "/api/bmc/sensors": { sensors: [{ id: "inlet", name: "Inlet", value: 24, unit: "C", status: "ok" }] },
    "/api/bmc/events": { events: [] },
    "/api/bmc/history": { interval_s: 30, series: [] },
  };
  vm.runInNewContext(script, {
    document, CustomEvent: CustomEventDouble,
    Date: { now: () => now },
    setInterval: (handler) => { tick = handler; },
    fetch: async (url) => { calls.push(url); return { ok: true, json: async () => values[url] }; },
  });
  await document.ready();
  await settle();
  assert.deepEqual(calls, ["/api/capabilities"]);   // tab not open: nothing polled

  tick();
  await settle();
  assert.equal(calls.length, 1);

  panel.hidden = false;
  document.dispatchEvent(new CustomEventDouble("console:tab", { detail: "monitoring" }));
  await settle();
  assert.deepEqual(calls.slice(1).sort(),
    ["/api/bmc/events", "/api/bmc/health", "/api/bmc/history", "/api/bmc/sensors", "/hub/api/fan-labels?server=%40bmc"]);
  const firstRow = nodes["bmc-sensors"].children[0];

  // Same data five seconds later: rows are kept, history is not refetched.
  calls.length = 0;
  now += 5000;
  tick();
  await settle();
  assert.deepEqual(calls.sort(), ["/api/bmc/events", "/api/bmc/health", "/api/bmc/sensors"]);
  assert.equal(nodes["bmc-sensors"].children[0], firstRow);

  // A changed reading rebuilds the list; history comes back after 30 s.
  values["/api/bmc/sensors"] = { sensors: [{ id: "inlet", name: "Inlet", value: 31, unit: "C", status: "ok" }] };
  calls.length = 0;
  now += 30000;
  tick();
  await settle();
  assert.ok(calls.includes("/api/bmc/history"));
  assert.ok(calls.includes("/hub/api/fan-labels?server=%40bmc"));
  assert.notEqual(nodes["bmc-sensors"].children[0], firstRow);
  assert.match(text(nodes["bmc-sensors"].children[0]), /31 C/);
});

test("fan labels show alongside raw fan names, stay read-only for viewers, and render as text", async () => {
  const xss = "<img src=x onerror=alert(1)>";
  const h = await harness(true, {
    "/hub/api/fan-labels?server=%40bmc": {
      server: "@bmc", labels: { FAN4: xss }, can_edit: false, max_length: 64,
    },
  });
  const fanRow = h.sensors.children[1];
  assert.match(text(fanRow), /<img src=x onerror=alert\(1\)> \(FAN4\)/);
  assert.equal(fanRow.children[0].children.length, 0);   // viewer: no edit button
  assert.equal(text(h.sensors.children[0]), "Inlet | 24.1 C | ok");
});

test("operators can label, update, clear, and cancel fan labels without losing an open editor", async () => {
  const tab = { hidden: false };
  const panel = { hidden: false };
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"),
                  "bmc-dimm-temps": element("ul"), "bmc-events": element("ul") };
  const document = documentDouble(nodes, {
    querySelector: (selector) => selector.includes("data-panel-tab") ? panel : tab,
  });
  const puts = [];
  let serverLabels = {};
  let nextPut = null;
  let tick;
  const sensorsReply = { sensors: [
    { name: "Inlet", value: 24, unit: "C", status: "ok" },
    { id: "fan1", name: "FAN1", value: 1800, unit: "RPM", status: "ok" },
  ] };
  vm.runInNewContext(script, {
    document, CustomEvent: CustomEventDouble,
    setInterval: (handler) => { tick = handler; },
    fetch: async (url, options = {}) => {
      if (options.method === "PUT" && url === "/hub/api/fan-labels") {
        const body = JSON.parse(options.body);
        puts.push(body);
        if (nextPut) {
          const reply = nextPut;
          nextPut = null;
          return { ok: false, status: reply.status, json: async () => reply.body };
        }
        if (body.label && body.label.trim()) serverLabels = { ...serverLabels, [body.fan]: body.label.trim() };
        else { const copy = { ...serverLabels }; delete copy[body.fan]; serverLabels = copy; }
        return { ok: true, status: 200, json: async () => ({
          server: body.server, labels: serverLabels, can_edit: true, max_length: 64,
        }) };
      }
      const values = {
        "/api/capabilities": { bmc: true },
        "/api/bmc/health": { reachable: true, stale: false, observed_at: "2026-11-15T12:00:00Z" },
        "/api/bmc/sensors": sensorsReply,
        "/api/bmc/events": { events: [] },
        "/api/bmc/history": { interval_s: 30, series: [] },
        "/hub/api/fan-labels?server=%40bmc": { server: "@bmc", labels: serverLabels, can_edit: true, max_length: 64 },
      };
      return { ok: true, json: async () => values[url] };
    },
  });
  await document.ready();
  await settle();

  // Non-fan row has no edit button; fan row offers Label.
  assert.equal(nodes["bmc-sensors"].children[0].children[0].tag, "span");
  assert.equal(nodes["bmc-sensors"].children[0].children[0].children.length, 0);
  const labelBtn = nodes["bmc-sensors"].children[1].children[0].children[1];
  assert.equal(labelBtn.textContent, "Label");

  // Open editor; a background poll with changed RPM must not wipe the open editor.
  labelBtn.listeners.click();
  let form = nodes["bmc-sensors"].children[1].children[4];
  assert.equal(form.className, "fan-label-editor");
  assert.match(text(form), /Raw fan: FAN1/);
  const input = form.children[1];
  input.value = "Front intake";
  sensorsReply.sensors[1].value = 2100;
  tick();
  await settle();
  assert.equal(nodes["bmc-sensors"].children[1].children[4], form);
  assert.equal(input.value, "Front intake");

  // Server refusal keeps the editor open and displays the error.
  nextPut = { status: 400, body: { error: "label must be at most 64 characters" } };
  form.listeners.submit({ preventDefault() {} });
  await settle();
  await settle();
  assert.match(text(nodes["bmc-sensors"].children[1].children[4]), /at most 64 characters/);

  // Saving updates the row with raw FAN1 preserved and emits bmc:fan-labels.
  form = nodes["bmc-sensors"].children[1].children[4];
  form.children[1].value = "Front intake";
  form.listeners.submit({ preventDefault() {} });
  await settle();
  await settle();
  assert.deepEqual(puts[1], { server: "@bmc", fan: "FAN1", label: "Front intake" });
  assert.match(text(nodes["bmc-sensors"].children[1]), /Front intake \(FAN1\)/);
  assert.match(text(nodes["bmc-sensors"].children[1]), /2100 RPM/);
  const emitted = document.events.filter((event) => event.type === "bmc:fan-labels");
  assert.deepEqual(JSON.parse(JSON.stringify(emitted[emitted.length - 1].detail)),
                   { server: "@bmc", labels: { FAN1: "Front intake" } });

  // Clearing reverts to raw FAN1.
  nodes["bmc-sensors"].children[1].children[0].children[1].listeners.click();
  form = nodes["bmc-sensors"].children[1].children[4];
  const clearBtn = form.children.find((child) => child.textContent === "Clear");
  clearBtn.listeners.click();
  await settle();
  await settle();
  assert.deepEqual(puts[2], { server: "@bmc", fan: "FAN1", label: "" });
  assert.match(text(nodes["bmc-sensors"].children[1]), /FAN1 \| Label/);
  assert.doesNotMatch(text(nodes["bmc-sensors"].children[1]), /Front intake/);

  // Cancel closes the editor and applies readings arrived while editing.
  nodes["bmc-sensors"].children[1].children[0].children[1].listeners.click();
  sensorsReply.sensors[1].value = 2400;
  tick();
  await settle();
  form = nodes["bmc-sensors"].children[1].children[4];
  form.children.find((child) => child.textContent === "Cancel").listeners.click();
  assert.match(text(nodes["bmc-sensors"].children[1]), /2400 RPM/);
});

test("IPMI target requests and renders fan labels scoped to that server", async () => {
  const now = Date.now() / 1000;
  const h = await harness(false, {
    "/hub/api/fleet": { servers: [{ name: "x9-lab", state: "ok", power: "on",
      checked_epoch: now, checked: "2026-12-06T17:00:00-0600" }] },
    "/hub/api/bmc/x9-lab/sensors": { sensors: [{ name: "FANA", value: 900, unit: "RPM", status: "ok" }] },
    "/hub/api/bmc/x9-lab/events": { events: [] },
    "/hub/api/fan-labels?server=x9-lab": { server: "x9-lab", labels: { FANA: "PCIe bay" }, can_edit: false },
  });
  assert.ok(h.calls.some(([url]) => url === "/hub/api/fan-labels?server=x9-lab"));
  assert.match(text(h.sensors.children[0]), /PCIe bay \(FANA\)/);
});

// The page script waits for a console status after a failed check, so start it without awaiting it.
const startOnly = { async ready() { for (const handler of this.listeners.DOMContentLoaded || []) handler(); } };

test("BMC view appears once the console learns of the BMC after a failed first check", async () => {
  const h = await harness(true, { "/api/capabilities": undefined }, startOnly);
  assert.equal(h.tab.hidden, true);
  h.document.dispatchEvent({ type: "console:status", detail: { capabilities: null, fleet: null } });
  await settle();
  assert.equal(h.tab.hidden, true);
  h.document.dispatchEvent({ type: "console:status", detail: { capabilities: { bmc: true }, fleet: null } });
  for (let i = 0; i < 3; i++) await settle();
  assert.equal(h.tab.hidden, false);
});

test("an IPMI target is still found when the first fleet check fails", async () => {
  const h = await harness(false, { "/hub/api/fleet": undefined }, startOnly);
  assert.equal(h.tab.hidden, true);
  h.document.dispatchEvent({ type: "console:status",
    detail: { capabilities: { bmc: false }, fleet: { servers: [{ name: "x9-lab" }] } } });
  for (let i = 0; i < 3; i++) await settle();
  assert.equal(h.tab.hidden, false);
});

const { timeline, pageOf, exportPage, selected } = require("../web/event_review.js");

test("event pages deduplicate within a generation and retain late history across filtering", () => {
  const old = { id: 1, date: "12/01/2026", time: "09:10:00", sensor: "Fan", event: "failure" };
  const newEvent = { id: 2, ts: "2026-12-10T10:30:10+02:00", severity: "ok", message: "Memory online" };
  const late = { id: 3, ts: "2026-11-01T15:20:11Z", message: "power warning" };
  const page = events => ({ target: "A", generation: 4, events });
  const pages = [page([old, newEvent]), page([newEvent, late]),
    { ...page([{ id: 4 }]), target: "B" }, { ...page([{ id: 5 }]), generation: 3 }];
  const initial = JSON.stringify(pages);
  const all = timeline("A", 4, pages);
  assert.deepEqual(all.map(row => row.identity), ["2", "1", "3"]);
  assert.equal(all[0].time, "2026-12-10T08:30:10.000Z");
  assert.equal(pageOf(all, "FAN", 2).count, 1);
  assert.equal(pageOf(all, "", 0).count, 3);
  assert.equal(JSON.stringify(pages), initial);
  assert.equal(timeline("A", 5, pages).length, 0);
});

test("an untimed IPMI event keeps the reason it has no time", () => {
  const rows = timeline("x9", 1, [{ target: "x9", generation: 1, events: [
    { id: "e", ts: null, time_note: "logged before the BMC clock was set", message: "Voltage VBAT low" },
    { id: "f", ts: "2026-11-02T14:05:31", message: "FAN1 lower critical" }] }]);
  const untimed = rows.find(row => row.identity === "e");
  assert.equal(untimed.time, null);
  assert.equal(untimed.timeNote, "logged before the BMC clock was set");
  assert.equal(rows.find(row => row.identity === "f").time, "2026-11-02T14:05:31");
});

test("firmware severity aliases and same-numbered entries from separate logs stay distinct", () => {
  const rows = timeline("lab", 1, [{ target: "lab", generation: 1, events: [
    { id: 1, log: "SEL", severity: "warn", message: "Fan low" },
    { id: 1, log: "Audit", severity: "crit", message: "Power fault" }] }]);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows.map(row => row.severity).sort(), ["critical", "warning"]);
});

test("export whitelists only reviewed rows and rejects malformed dates and untrusted strings", () => {
  const events = Array.from({ length: 512 }, (_, i) => ({
    id: "private-" + i, ts: "2026-02-30T01:00:00Z", severity: "private",
    message: "Private fan warning token-" + i, password: "not-for-export" }));
  events[500] = { id: 500, sensor: "Memory", event: "critical" };
  const records = timeline("lab", 1, [{ target: "lab", generation: 1, events }]);
  assert.equal(records.length, 500);
  const first = pageOf(records, "", 0);
  assert.equal(first.pages, 50);
  assert.equal(first.rows.length, 10);
  assert.equal(pageOf(records, "", 99).index, 49);
  assert.deepEqual(JSON.parse(exportPage(first)), Array(10).fill({ time: null, severity: "warning", category: "fan" }));
  assert.deepEqual(JSON.parse(exportPage(pageOf(records, "Memory", 0))),
    [{ time: null, severity: "critical", category: "memory" }]);
  assert.deepEqual(JSON.parse(exportPage(pageOf(records, "missing", 0))), []);
});

test("a late event reply cannot populate a different server or a closed panel", async () => {
  const panel = element("details"), reload = element("button"), notice = element();
  panel.open = true;
  const pending = [], shown = [];
  const select = selected(panel, { clear() { shown.length = 0; }, update(name) { shown.push(name); } },
    notice, reload, url => new Promise(resolve => pending.push(server => {
      assert.match(url, /^\/hub\/api\/bmc\/[AB]\/events$/);
      resolve({ ok: true, json: async () => ({ server, events: [] }) });
    })));
  const a = select("A"), b = select("B");
  pending[1]("B");
  await b;
  pending[0]("A");
  await a;
  assert.deepEqual(shown, ["B"]);
  const mismatch = reload.onclick();
  pending[2]("A");
  await mismatch;
  assert.deepEqual(shown, []);
  assert.match(notice.textContent, /Unable/);
  const closing = reload.onclick();
  panel.open = false;
  await panel.ontoggle();
  pending[3]("B");
  await closing;
  assert.deepEqual(shown, []);
});

test("unsupported acknowledgement stays disabled and local filtering leaves the archive workflow separate", () => {
  const tools = element(), list = element("ul");
  const document = documentDouble();
  const context = { document };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/event_review.js"), "utf8"), context);
  const view = context.kvmEventReview.attach(tools, list);
  view.update("lab", { events: [{ message: "<b>critical</b>" }, { message: "Fan OK" }] });
  const [input, , , count] = tools.children[1].children;
  const [save, acknowledge, archive] = tools.children[2].children;
  assert.equal(acknowledge.disabled, true);
  assert.equal(acknowledge.onclick, undefined);
  assert.equal(archive.href, "/servers.html?routine=1#server-lab");
  input.value = "fan";
  input.oninput();
  assert.match(count.textContent, /1 of 2/);
  assert.equal(list.children.length, 1);
  input.value = "";
  input.oninput();
  assert.equal(list.children.length, 2);
  view.update("lab", { events: [{ message: "Warning", acknowledged: true }] });
  assert.doesNotMatch(text(list), /Acknowledged/);
  view.update("lab", { acknowledgement_supported: true, events: [{ message: "Warning", acknowledged: true }] });
  assert.match(text(list), /Acknowledged/);
  view.update("lab", { events: [] });
  assert.equal(save.disabled, true);
  assert.match(text(list), /No events/);
});

// ---- the fan label editor across polls ------------------------------------------------------

const findNode = (node, match) => match(node) ? node
  : (node.children || []).map((child) => findNode(child, match)).find(Boolean);

async function editorPage() {
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"),
                  "bmc-dimm-temps": element("ul"), "bmc-events": element("ul") };
  const document = documentDouble(nodes, { querySelector: () => ({ hidden: false }) });
  const state = { down: false, putFails: false, sensors: [{ name: "FAN1", value: 1800, unit: "RPM", status: "ok" }] };
  let tick;
  vm.runInNewContext(script, {
    document, CustomEvent: CustomEventDouble, setInterval: (handler) => { tick = handler; },
    fetch: async (url, options = {}) => {
      const reply = (body) => ({ ok: true, status: 200, json: async () => body });
      if (options.method === "PUT") return state.putFails ? { ok: false, status: 502, json: async () => ({}) } : reply({});
      if (state.down) return { ok: false, status: 502 };
      if (url === "/api/capabilities") return reply({ bmc: true });
      if (url === "/api/bmc/health") return reply({ reachable: true, stale: false, power: { state: "on" } });
      if (url === "/api/bmc/sensors") return reply({ sensors: state.sensors });
      if (url === "/api/bmc/events") return reply({ events: [] });
      if (url.startsWith("/hub/api/fan-labels")) return reply({ labels: {}, can_edit: true });
      return { ok: false, status: 404 };
    },
  });
  await document.ready();
  await settle();
  const list = nodes["bmc-sensors"];
  const find = (match) => findNode(list, match);
  return { list, state, find, poll: async () => { await tick(); await settle(); },
    input: () => find((node) => node.tag === "input"),
    button: (label) => find((node) => node.tag === "button" && node.textContent === label) };
}

test("after a failed poll the sensors and the open editor come back, with the typed text", async () => {
  const h = await editorPage();
  h.button("Label").listeners.click();
  h.input().value = "Front intake";
  h.state.down = true;
  await h.poll();
  await h.poll();
  h.state.down = false;
  await h.poll();
  assert.match(text(h.list), /FAN1/);
  assert.equal(h.input().value, "Front intake");
  h.button("Cancel").listeners.click();
  assert.equal(h.input(), undefined);
  h.button("Label").listeners.click();
  assert.equal(h.input().value, "", "a cancelled draft is not offered again");
});

test("a poll does not redraw over an editor that is on screen", async () => {
  const h = await editorPage();
  h.button("Label").listeners.click();
  const input = h.input();
  h.state.sensors = [{ name: "FAN1", value: 2400, unit: "RPM", status: "ok" }];
  await h.poll();
  assert.equal(h.input(), input);
});

test("the list keeps updating when the fan being edited is no longer reported", async () => {
  const h = await editorPage();
  h.button("Label").listeners.click();
  h.input().value = "Front intake";
  h.state.down = true;
  await h.poll();
  h.state.down = false;
  h.state.sensors = [];
  await h.poll();
  assert.match(text(h.list), /No sensor readings/);
  h.state.sensors = [{ name: "FAN1", value: 1800, unit: "RPM", status: "ok" }];
  await h.poll();
  assert.equal(h.input().value, "Front intake");
});

test("a failed label save keeps the typed text", async () => {
  const h = await editorPage();
  h.button("Label").listeners.click();
  h.input().value = "Front intake";
  h.state.putFails = true;
  h.find((node) => node.tag === "form").listeners.submit({ preventDefault() {} });
  await settle();
  assert.match(text(h.list), /Could not save label/);
  assert.equal(h.input().value, "Front intake");
});
