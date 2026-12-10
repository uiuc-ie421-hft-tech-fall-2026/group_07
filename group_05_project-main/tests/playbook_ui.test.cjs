const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/playbook.js"), "utf8");

test("first test runs only the hub preview the operator saw", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-takeover": element("button"),
                  "playbook-status": element() };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => ({ session: url.endsWith("/playbook") && options.method === "POST"
        ? { id: "p1", state: "observed", test: { id: "read_bmc_sensors" }, result: { status: "observed" } }
        : null }) };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["playbook-start"].disabled, true);
  document.dispatchEvent(new CustomEventDouble("console:status", { detail: { triagePreview: {
    next_test: { id: "read_bmc_sensors" } } } }));
  assert.equal(nodes["playbook-start"].disabled, false);
  await nodes["playbook-start"].listeners.click();
  assert.equal(calls[1][0], "/hub/api/agent/playbook");
  assert.equal(JSON.parse(calls[1][1].body).expected_test, "read_bmc_sensors");
  assert.match(nodes["playbook-status"].textContent, /read_bmc_sensors: observed/);
});
