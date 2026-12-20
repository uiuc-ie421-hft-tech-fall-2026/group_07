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

test("manual work is recorded only after takeover and displayed as operator reported", async () => {
  const submit = element("button");
  const form = element("form");
  form.querySelector = () => submit;
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element(),
                  "playbook-action": form, "playbook-action-note": element("textarea") };
  const calls = [];
  const document = documentDouble(nodes);
  const first = { id: "p5", state: "observed", test: { id: "read_bmc_sensors" },
                  result: { status: "observed" } };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      const session = url.endsWith("/takeover") ? { ...first, state: "taken_over" } :
        url.endsWith("/action") ? { ...first, state: "taken_over", manual_actions: [
          { note: "Checked cable", status: "operator_reported" }] } : first;
      return { ok: true, json: async () => ({ session }) };
    },
  });
  await document.ready();
  await settle();
  assert.equal(form.hidden, true);
  await nodes["playbook-takeover"].listeners.click();
  assert.equal(form.hidden, false);
  nodes["playbook-action-note"].value = "Checked cable";
  await form.listeners.submit({ preventDefault() {} });
  assert.equal(calls.at(-1)[0], "/hub/api/agent/playbook/action");
  assert.equal(JSON.parse(calls.at(-1)[1].body).note, "Checked cable");
  assert.equal(submit.disabled, false);
  assert.match(nodes["playbook-status"].textContent, /Operator-reported work.*Checked cable/);
});


function targetHarness({ hash = "#console=lab-a", initial = null, respond } = {}) {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element() };
  const document = documentDouble(nodes);
  const calls = [];
  const windowListeners = {};
  const location = { hash };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble, location,
    window: { addEventListener(name, handler) { windowListeners[name] = handler; } },
    fetch: async (url, options) => {
      calls.push([url, options]);
      const reply = respond ? await respond(url, options) : { session: initial };
      return { ok: true, json: async () => reply };
    },
  });
  const preview = (server, testId, revision = `${server}-rev`, method = "GET") => new CustomEventDouble("console:status", {
    detail: { updatedAt: 1000, observation: { observed_at_unix_ms: 1000 }, triagePreview: {
      next_test: { id: testId, method },
      target: { server, endpoint_revision: revision },
      evidence_scope: ["selected-bmc", "hub-console-unlinked"],
    } },
  });
  const changeTarget = (server) => {
    location.hash = server ? `#console=${server}` : "#console";
    windowListeners.hashchange?.();
  };
  return { document, nodes, calls, preview, changeTarget };
}

test("targeted preview shows its evidence scope and starts with its endpoint revision", async () => {
  const h = targetHarness({ respond: (url, options) => {
    if (options.method === "POST") {
      const body = JSON.parse(options.body);
      return { session: { id: "pa", state: "observed",
        target: { server: "lab-a", endpoint_revision: "lab-a-rev" },
        test: { id: body.expected_test }, result: { status: "observed" } } };
    }
    return { session: null };
  } });
  await h.document.ready();
  await settle();

  h.document.dispatchEvent(h.preview("lab-b", "read_bmc_events"));
  assert.equal(h.nodes["playbook-start"].disabled, true);
  h.document.dispatchEvent(h.preview("lab-a", "read_bmc_sensors"));
  assert.equal(h.nodes["playbook-start"].disabled, false);
  assert.match(h.nodes["playbook-status"].textContent,
    /Preview for lab-a: read_bmc_sensors; evidence selected-bmc, hub-console-unlinked; seen /);
  h.document.dispatchEvent(h.preview("lab-a", "read_bmc_events"));
  assert.match(h.nodes["playbook-status"].textContent, /Preview for lab-a: read_bmc_events/);

  await h.nodes["playbook-start"].listeners.click();
  const post = h.calls.find(([, options]) => options.method === "POST");
  assert.deepEqual(JSON.parse(post[1].body), {
    expected_test: "read_bmc_events", server: "lab-a", endpoint_revision: "lab-a-rev" });
  assert.match(h.nodes["playbook-status"].textContent, /Target lab-a · read_bmc_events: observed/);
});

test("manual previews and unbound legacy sessions are explicit and inert", async () => {
  const legacy = { id: "legacy", state: "awaiting_next_test", test: { id: "read_bmc_sensors" },
                   result: { status: "observed" }, next_test: { id: "read_bmc_events" } };
  const h = targetHarness({ initial: legacy });
  await h.document.ready();
  await settle();
  assert.equal(h.nodes["playbook-continue"].hidden, true);
  assert.equal(h.nodes["playbook-takeover"].hidden, true);
  assert.match(h.nodes["playbook-status"].textContent, /no target binding.*read-only/);

  h.document.dispatchEvent(h.preview("lab-a", "collect_edac", "lab-a-rev", "manual"));
  assert.match(h.nodes["playbook-status"].textContent, /collect_edac.*Manual-only step/);
});

test("switching machines discards the old preview and a late result from it", async () => {
  let releaseStart;
  const started = new Promise((resolve) => { releaseStart = resolve; });
  const h = targetHarness({ respond: (url, options) => {
    if (options.method === "POST") return { session: started.then(() => ({ id: "late", state: "observed",
      target: { server: "lab-a", endpoint_revision: "lab-a-rev" },
      test: { id: "read_bmc_sensors" }, result: { status: "observed" } })) };
    return { session: null };
  } });
  await h.document.ready();
  await settle();
  h.document.dispatchEvent(h.preview("lab-a", "read_bmc_sensors"));
  assert.equal(h.nodes["playbook-start"].disabled, false);

  const pressed = h.nodes["playbook-start"].listeners.click();
  await settle();
  assert.equal(h.calls.filter(([, options]) => options.method === "POST").length, 1);
  h.changeTarget("lab-b");
  assert.equal(h.nodes["playbook-start"].disabled, true);
  assert.match(h.nodes["playbook-status"].textContent, /Server changed to lab-b/);

  releaseStart();
  await pressed;
  assert.doesNotMatch(h.nodes["playbook-status"].textContent, /late: observed|Target lab-a/);
  h.document.dispatchEvent(h.preview("lab-b", "read_bmc_events"));
  assert.equal(h.nodes["playbook-start"].disabled, false);
  assert.match(h.nodes["playbook-status"].textContent, /Preview for lab-b: read_bmc_events/);
});


test("a fresh preview on another server can supersede its pending session", async () => {
  const pending = { id: "pa", state: "awaiting_next_test",
    target: { server: "lab-a", endpoint_revision: "lab-a-rev" },
    test: { id: "read_bmc_sensors" }, result: { status: "observed" },
    next_test: { id: "read_bmc_events" } };
  const h = targetHarness({ initial: pending });
  await h.document.ready();
  await settle();
  assert.equal(h.nodes["playbook-continue"].hidden, false);

  h.changeTarget("lab-b");
  assert.equal(h.nodes["playbook-continue"].hidden, true);
  assert.equal(h.nodes["playbook-start"].disabled, true);
  h.document.dispatchEvent(h.preview("lab-b", "read_bmc_events"));
  assert.equal(h.nodes["playbook-start"].disabled, false);
  assert.match(h.nodes["playbook-status"].textContent, /Preview for lab-b: read_bmc_events/);
});

test("takeover cancels a pending follow-up response instead of applying it", async () => {
  let releaseContinue;
  const continued = new Promise((resolve) => { releaseContinue = resolve; });
  const first = { id: "pb", state: "awaiting_next_test",
    target: { server: "lab-a", endpoint_revision: "lab-a-rev" },
    test: { id: "read_bmc_sensors" }, result: { status: "observed" },
    next_test: { id: "read_bmc_events" } };
  const h = targetHarness({ respond: (url) => {
    if (url.endsWith("/continue")) return { session: continued.then(() => ({ ...first, state: "observed",
      test: { id: "read_bmc_events" }, next_test: null })) };
    if (url.endsWith("/takeover")) return { session: { ...first, state: "taken_over", next_test: null } };
    return { session: first };
  } });
  await h.document.ready();
  await settle();
  assert.equal(h.nodes["playbook-continue"].hidden, false);

  const followupDone = h.nodes["playbook-continue"].listeners.click();
  await settle();
  const takeoverDone = h.nodes["playbook-takeover"].listeners.click();
  await takeoverDone;
  releaseContinue();
  await followupDone;
  assert.match(h.nodes["playbook-status"].textContent, /taken_over/);
  assert.doesNotMatch(h.nodes["playbook-status"].textContent, /read_bmc_events: observed/);
  assert.equal(h.nodes["playbook-continue"].hidden, true);
});
