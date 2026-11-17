const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/bmc_monitoring.js"), "utf8");

async function harness(enabled, overrides = {}) {
  const tab = { hidden: true };
  const nodes = { "bmc-health": element(), "bmc-sensors": element("ul"), "bmc-events": element("ul") };
  const calls = [];
  const document = documentDouble(nodes, { querySelector: () => tab });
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
  return { tab, health: nodes["bmc-health"], sensors: nodes["bmc-sensors"], events: nodes["bmc-events"], calls };
}

test("BMC view stays hidden when capability is off", async () => {
  const h = await harness(false);
  assert.equal(h.tab.hidden, true);
  assert.deepEqual(h.calls.map(([url]) => url), ["/api/capabilities"]);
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
});

test("BMC view reports an unreachable sidecar instead of stale rows", async () => {
  const h = await harness(true, { "/api/bmc/sensors": undefined });
  assert.match(h.health.textContent, /unavailable.*503/);
  assert.equal(h.health.dataset.tone, "fault");
  assert.equal(h.sensors.children.length, 0);
  assert.equal(h.events.children.length, 0);
});
