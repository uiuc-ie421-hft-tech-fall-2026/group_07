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
    ["/api/bmc/events", "/api/bmc/health", "/api/bmc/history", "/api/bmc/sensors"]);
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
  assert.notEqual(nodes["bmc-sensors"].children[0], firstRow);
  assert.match(text(nodes["bmc-sensors"].children[0]), /31 C/);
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
