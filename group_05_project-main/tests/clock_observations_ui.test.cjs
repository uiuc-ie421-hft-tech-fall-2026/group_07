const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/clock_observations_ui.js"), "utf8");

async function run(record) {
  const nodes = { "clock-observation-refresh": element("button"),
                  "clock-observation-status": element(), "clock-observation-list": element("ul") };
  const document = documentDouble(nodes);
  const calls = [];
  vm.runInNewContext(script, { document, fetch: async (url, options) => {
    calls.push([url, options]);
    return { ok: true, json: async () => record };
  } });
  await document.ready();
  await nodes["clock-observation-refresh"].listeners.click();
  return { nodes, calls };
}

test("empty clock observation makes no timing health claim", async () => {
  const { nodes, calls } = await run(null);
  assert.match(nodes["clock-observation-status"].textContent, /No timing health conclusion/);
  assert.equal(nodes["clock-observation-list"].children.length, 0);
  assert.equal(calls[0][0], "/api/diagnostics/clock/latest");
  assert.equal(calls[0][1].credentials, "same-origin");
});

test("discovered PTP devices remain capability evidence only", async () => {
  const { nodes } = await run({ machine_id: "target-01", observed_at: "2026-12-12T12:00:00Z",
    clocks: [{ id: "ptp0", name: "eth0 PHC" }] });
  assert.match(nodes["clock-observation-status"].textContent, /offset, and drift are unmeasured/);
  assert.match(text(nodes["clock-observation-list"]), /ptp0.*eth0 PHC/);
});
