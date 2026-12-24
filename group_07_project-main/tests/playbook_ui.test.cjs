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

test("CMOS proposal renders inertly, links the review, actuates nothing, and goes obsolete on target change", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element(),
                  "playbook-cmos-proposal": element("button"), "playbook-cmos": element("p"),
                  "playbook-cmos-review-line": element("p"), "playbook-cmos-review": element("a") };
  const calls = [];
  const document = documentDouble(nodes);
  const location = { hash: "#console=lab-a", replace() {} };
  const windowListeners = {};
  const proposal = {
    status: "proposal",
    server: "lab-a", endpoint_revision: "rev1",
    proposal: { server: "lab-a", controller_machine: "lab-a", mapping_revision: "rev1",
                layout_version: 3, power_state: "off", sampled_at: "2026-12-20T03:00:00Z",
                reason: "reason text", manual_recovery: "manual recovery text" },
  };
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble, location,
    window: { addEventListener(name, handler) { windowListeners[name] = handler; } },
    fetch: async (url, options) => {
      calls.push([url, options]);
      if (url.includes("cmos-proposal")) return { ok: true, json: async () => proposal };
      return { ok: true, json: async () => ({ session: null }) };
    },
  });
  await document.ready();
  await settle();

  await nodes["playbook-cmos-proposal"].listeners.click();
  await settle();
  const proposalCalls = calls.filter(([url]) => url.includes("cmos-proposal"));
  assert.equal(proposalCalls.length, 1);
  assert.equal(proposalCalls[0][0], "/hub/api/agent/playbook/cmos-proposal?server=lab-a");
  // Zero actuation: every call in the whole flow is a GET; no body, no token anywhere.
  assert.equal(calls.every(([, options]) => !options || !options.method || options.method === "GET"), true);
  assert.equal(calls.every(([, options]) => !options || !options.body), true);
  assert.match(nodes["playbook-cmos"].textContent, /pins reach lab-a/);
  assert.match(nodes["playbook-cmos"].textContent, /power off/);
  assert.match(nodes["playbook-cmos"].textContent, /mapping revision rev1/);
  assert.match(nodes["playbook-cmos"].textContent, /manual recovery text/);
  assert.equal(nodes["playbook-cmos"].hidden, false);
  assert.equal(nodes["playbook-cmos-review-line"].hidden, false);
  assert.equal(nodes["playbook-cmos-review"].href, "#console=lab-a");
  assert.match(nodes["playbook-cmos-review"].textContent, /lab-a/);

  // Changing the displayed machine obsoletes the rendered proposal immediately.
  location.hash = "#console=lab-b";
  windowListeners.hashchange();
  await settle();
  assert.equal(nodes["playbook-cmos"].hidden, true);
  assert.equal(nodes["playbook-cmos"].textContent, "");
  assert.equal(nodes["playbook-cmos-review-line"].hidden, true);
});

test("a denied CMOS proposal shows the refusal and offers no review link", async () => {
  const nodes = { "playbook-start": element("button"), "playbook-continue": element("button"),
                  "playbook-verify": element("button"), "playbook-inspect-image": element("button"),
                  "playbook-takeover": element("button"), "playbook-status": element(),
                  "playbook-cmos-proposal": element("button"), "playbook-cmos": element("p"),
                  "playbook-cmos-review-line": element("p"), "playbook-cmos-review": element("a") };
  const calls = [];
  const document = documentDouble(nodes);
  const location = { hash: "#console=lab-a", replace() {} };
  const windowListeners = {};
  vm.runInNewContext(script, { document, CustomEvent: CustomEventDouble, location,
    window: { addEventListener(name, handler) { windowListeners[name] = handler; } },
    fetch: async (url, options) => {
      calls.push([url, options]);
      if (url.includes("cmos-proposal")) {
        return { ok: true, json: async () => ({ status: "denied", reason: "power_not_off",
          detail: "CMOS clear refused as a proposal: 'lab-a' reports power 'on', not off." }) };
      }
      return { ok: true, json: async () => ({ session: null }) };
    },
  });
  await document.ready();
  await settle();
  await nodes["playbook-cmos-proposal"].listeners.click();
  await settle();
  assert.match(nodes["playbook-cmos"].textContent, /refused/);
  assert.equal(nodes["playbook-cmos-review-line"].hidden, true);
  // No selection at all: not even a fetch is attempted.
  location.hash = "";
  windowListeners.hashchange();
  await settle();
  calls.length = 0;
  await nodes["playbook-cmos-proposal"].listeners.click();
  await settle();
  assert.equal(calls.filter(([url]) => url.includes("cmos-proposal")).length, 0);
  assert.match(nodes["playbook-cmos"].textContent, /Select a server/);
});

async function cmosHarness() {
  const ids = ["start", "continue", "verify", "inspect-image", "takeover", "status", "cmos-proposal",
    "cmos", "cmos-review-line", "cmos-review"];
  const nodes = Object.fromEntries(ids.map((id) => ["playbook-" + id, element()]));
  const document = documentDouble(nodes);
  const location = { hash: "#console=lab-a" };
  const windowListeners = {};
  const held = [];
  vm.runInNewContext(script, { document, location, CustomEvent: CustomEventDouble,
    window: { addEventListener(name, handler) { windowListeners[name] = handler; } },
    fetch: async (url, options) => {
      if (url === "/hub/api/agent/playbook" && options.method === "GET") return { ok: true, json: async () => ({ session: null }) };
      return new Promise((resolve) => held.push({ url, reply: (body) => resolve({ ok: true, json: async () => body }) }));
    } });
  await document.ready();
  await settle();
  const preview = () => document.dispatchEvent(new CustomEventDouble("console:status", { detail: {
    triagePreview: { next_test: { id: "read_bmc_sensors" }, target: { server: "lab-a" } } } }));
  return { nodes, location, windowListeners, held, preview };
}
const observed = { session: { id: "p1", state: "observed", target: { server: "lab-a" },
  test: { id: "read_bmc_sensors" }, result: { status: "observed" } } };

test("the CMOS proposal button works again after a server switch during a proposal", async () => {
  const h = await cmosHarness();
  const button = h.nodes["playbook-cmos-proposal"];
  const pending = button.listeners.click();
  h.location.hash = "#console=lab-b";
  h.windowListeners.hashchange();
  assert.equal(button.disabled, false);
  h.held[0].reply({ status: "refused", detail: "lab-a detail" });
  await pending;
  assert.equal(button.disabled, false);
  assert.doesNotMatch(h.nodes["playbook-cmos"].textContent, /lab-a detail/);
});

test("a CMOS proposal and a running test do not cancel each other", async () => {
  for (const order of [[1, 0], [0, 1]]) {
    const h = await cmosHarness();
    h.preview();
    const calls = [h.nodes["playbook-start"].listeners.click(), h.nodes["playbook-cmos-proposal"].listeners.click()];
    for (const index of order) {
      h.held[index].reply(index ? { status: "refused", detail: "pins do not reach lab-a" } : observed);
      await calls[index];
    }
    assert.match(h.nodes["playbook-status"].textContent, /read_bmc_sensors: observed/);
    assert.equal(h.nodes["playbook-cmos"].textContent, "pins do not reach lab-a");
    assert.equal(h.nodes["playbook-cmos-proposal"].disabled, false);
  }
});
