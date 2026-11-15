const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/bmc_monitoring.js"), "utf8");

function list() {
  return { children: [], appendChild(item) { this.children.push(item); }, replaceChildren() { this.children = []; } };
}

async function harness(enabled) {
  const tab = { hidden: true };
  const health = { textContent: "" };
  const sensors = list();
  const events = list();
  const nodes = { "bmc-health": health, "bmc-sensors": sensors, "bmc-events": events };
  const calls = [];
  let ready;
  const document = {
    hidden: false,
    querySelector: () => tab,
    getElementById: (id) => nodes[id],
    createElement: () => ({ textContent: "" }),
    addEventListener: (_event, callback) => { ready = callback; },
  };
  const values = {
    "/api/capabilities": { bmc: enabled },
    "/api/bmc/health": { reachable: true, stale: false, observed_at: "2026-11-15T12:00:00Z", power: { state: "on" } },
    "/api/bmc/sensors": { sensors: [{ name: "Inlet", value: 24.1, unit: "C", status: "ok" }] },
    "/api/bmc/events": { events: [{ ts: "2026-11-15T12:00:00Z", severity: "warn", message: "<img src=x>" }] },
  };
  vm.runInNewContext(script, {
    document, setInterval() {},
    fetch: async (url, options) => { calls.push([url, options]); return { ok: true, json: async () => values[url] }; },
  });
  await ready();
  await new Promise((resolve) => setImmediate(resolve));
  return { tab, health, sensors, events, calls };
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
  assert.match(h.sensors.children[0].textContent, /24.1 C/);
  assert.match(h.events.children[0].textContent, /<img src=x>/);
  assert.ok(h.calls.every(([, options]) => options.credentials === "same-origin"));
});
