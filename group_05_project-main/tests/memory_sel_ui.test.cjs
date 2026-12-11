const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/memory_sel_ui.js"), "utf8");

async function harness(fleet, events) {
  const nodes = { "memory-sel-refresh": element("button"), "memory-sel-status": element(),
                  "memory-sel-events": element("ul") };
  const document = documentDouble(nodes);
  const calls = [];
  vm.runInNewContext(script, { document, Array, encodeURIComponent,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url === "/hub/api/fleet" ? fleet : events };
    },
  });
  await document.ready();
  await nodes["memory-sel-refresh"].listeners.click();
  return { nodes, calls };
}

test("BMC memory event review shows bounded candidates without recording findings", async () => {
  const h = await harness({ servers: [{ name: "x9-lab" }] }, { events: [
    { sensor: "Voltage VBAT", event: "Lower Non-critical going low" },
    { sensor: "DIMM_A2", event: "ECC corrected", date: "12/11/26", time: "10:00" },
    { sensor_type: "Memory", sensor: "CPU0", event: "Uncorrectable error" },
  ] });
  assert.equal(h.nodes["memory-sel-events"].children.length, 2);
  assert.match(text(h.nodes["memory-sel-events"]), /DIMM_A2.*ECC corrected/);
  assert.doesNotMatch(text(h.nodes["memory-sel-events"]), /VBAT/);
  assert.match(h.nodes["memory-sel-status"].textContent, /review before recording/);
  assert.equal(h.calls.length, 2);
  assert.ok(h.calls.every(([, options]) => options.credentials === "same-origin"));
  assert.equal(h.calls[1][0], "/hub/api/bmc/x9-lab/events");
});

test("empty BMC event review does not claim memory health", async () => {
  const h = await harness({ servers: [{ name: "x9-lab" }] }, { events: [] });
  assert.match(h.nodes["memory-sel-status"].textContent, /does not establish memory health/);
  assert.equal(h.nodes["memory-sel-events"].children.length, 0);
});

test("ambiguous fleet does not query another BMC", async () => {
  const h = await harness({ servers: [{ name: "a" }, { name: "b" }] }, { events: [] });
  assert.equal(h.calls.length, 1);
  assert.equal(h.nodes["memory-sel-status"].dataset.tone, "fault");
});
