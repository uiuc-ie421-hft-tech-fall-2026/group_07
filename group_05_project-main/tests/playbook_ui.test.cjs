const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/playbook.js"), "utf8");

test("first test runs only the hub preview the operator saw", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"),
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

test("operator can run one offered follow-up and sees both steps complete", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element() };
  const calls = [];
  const document = documentDouble(nodes);
  const first = { id: "p2", state: "awaiting_next_test", test: { id: "read_bmc_sensors" },
                  result: { status: "observed" }, next_test: { id: "read_bmc_events" } };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => ({ session: url.endsWith("/continue")
        ? { ...first, state: "observed", test: { id: "read_bmc_events" }, next_test: null } : first }) };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["playbook-continue"].hidden, false);
  assert.match(nodes["playbook-continue"].textContent, /read_bmc_events/);
  await nodes["playbook-continue"].listeners.click();
  assert.equal(calls[1][0], "/hub/api/agent/playbook/continue");
  assert.equal(JSON.parse(calls[1][1].body).expected_test, "read_bmc_events");
  assert.equal(nodes["playbook-continue"].hidden, true);
  assert.match(nodes["playbook-status"].textContent, /read_bmc_events: observed/);
  assert.equal(nodes["playbook-verify"].hidden, false);
});

test("operator can recheck the first observation without claiming repair", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"), "playbook-takeover": element("button"),
                  "playbook-status": element() };
  const calls = [];
  const document = documentDouble(nodes);
  const first = { id: "p3", state: "observed", test: { id: "read_bmc_events" },
                  result: { status: "observed" }, steps: [{ test: { id: "read_bmc_sensors" },
                    result: { status: "observed" } }] };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => ({ session: url.endsWith("/verify")
        ? { ...first, outcome: { status: "unchanged", detail: "The first observation is unchanged." } }
        : first }) };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["playbook-verify"].hidden, false);
  await nodes["playbook-verify"].listeners.click();
  assert.equal(calls[1][0], "/hub/api/agent/playbook/verify");
  assert.equal(JSON.parse(calls[1][1].body).id, "p3");
  assert.match(nodes["playbook-status"].textContent, /Outcome check: unchanged/);
});

test("operator can request image inspection and see missing-frame result", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element() };
  const calls = [];
  const document = documentDouble(nodes);
  const first = { id: "p4", state: "observed", test: { id: "read_bmc_sensors" },
                  result: { status: "observed" } };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => ({ session: url.endsWith("/inspect-image")
        ? { ...first, image_inspection: { status: "unavailable", detail: "No fresh capture frame is available." } }
        : first }) };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["playbook-inspect-image"].hidden, false);
  await nodes["playbook-inspect-image"].listeners.click();
  assert.equal(calls[1][0], "/hub/api/agent/playbook/inspect-image");
  assert.equal(JSON.parse(calls[1][1].body).id, "p4");
  assert.match(nodes["playbook-status"].textContent, /Image inspection: unavailable.*No fresh capture frame/);
});
