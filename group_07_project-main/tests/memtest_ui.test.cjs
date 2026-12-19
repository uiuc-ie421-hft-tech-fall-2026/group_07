const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const { element, documentDouble } = require("./dom_double.cjs");

test("only a confirmed map match populates the review form, without saving", async () => {
  const review = element(), finding = element(), machine = element();
  const draft = {machine_id: "host", slot_label: "A2", locator: "CPU0_A2", confidence: 0.5, evidence: "Errors: 2"};
  finding.elements = Object.fromEntries(Object.keys(draft).map(key => [key, element()]));
  review.elements = {machine_id: {value: "host"}, transcript: {value: "Errors: 2"}};
  const document = documentDouble({"memtest-review": review, "memory-finding-form": finding,
    "memtest-result": element(), "component-map-machine": machine});
  const window = {confirm: () => false};
  const fetch = async url => {
    assert.equal(url, "/hub/api/memtest");
    return {ok: true, json: () => ({draft})};
  };
  vm.runInNewContext(fs.readFileSync(require.resolve("../web/memtest.js"), "utf8"), {document, window, fetch});
  await document.ready();
  const submit = () => review.listeners.submit({preventDefault() {}});
  await submit();
  assert.equal(machine.value, "");
  window.confirm = () => true;
  await submit();
  assert.equal(machine.value, "host");
  assert.equal(finding.elements.slot_label.value, "A2");
});

function mountMemtest({ machineId = "host-a", transcript = "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1",
                        initialDraft, fetch, confirm }) {
  const review = element("form");
  const finding = element("form");
  const status = element("p");
  const machine = element("input");
  const fields = ["machine_id", "slot_label", "locator", "evidence", "confidence"];
  finding.elements = Object.fromEntries(fields.map((key) => {
    const node = element("input");
    if (initialDraft && key in initialDraft) node.value = initialDraft[key];
    return [key, node];
  }));
  let saveCalls = 0;
  finding.addEventListener("submit", () => { saveCalls++; });
  if (initialDraft) machine.value = initialDraft.machine_id;
  review.elements = { machine_id: { value: machineId }, transcript: { value: transcript } };
  const document = documentDouble({
    "memtest-review": review, "memory-finding-form": finding,
    "memtest-result": status, "component-map-machine": machine,
  });
  let confirmCalls = 0;
  const window = { confirm: (message) => { confirmCalls++; return confirm(message); } };
  vm.runInNewContext(fs.readFileSync(require.resolve("../web/memtest.js"), "utf8"), { document, window, fetch });
  return {
    document, review, finding, status, machine,
    getConfirmCalls: () => confirmCalls,
    getSaveCalls: () => saveCalls,
    submit: () => review.listeners.submit({ preventDefault() {} }),
  };
}

test("exact reviewed locator drafts for matching host only without auto-saving", async () => {
  const existing = { machine_id: "host-b", slot_label: "A1", locator: "P1-DIMMA1",
                     evidence: "existing host-b draft", confidence: "0.4" };
  const draft = {
    machine_id: "host-a", slot_label: "A1", locator: "CPU0_A1", confidence: 0.5,
    evidence: "memtest; locator CPU0_A1; reported errors 4; failing addresses 0xABCDEF",
  };
  const nextStep = "Review the proposed slot and evidence before recording.";
  const requests = [];
  let allow = false;
  const app = mountMemtest({
    initialDraft: existing,
    confirm: (message) => {
      assert.match(message, /host-a, slot A1/);
      return allow;
    },
    fetch: async (url, options) => {
      requests.push([url, options.method, JSON.parse(options.body)]);
      return { ok: true, json: async () => ({ ...draft, addresses: ["0xABCDEF"], draft, next_step: nextStep }) };
    },
  });
  await app.document.ready();

  await app.submit();
  assert.equal(app.status.textContent, "Existing form left unchanged.");
  assert.equal(app.machine.value, "host-b");
  assert.equal(app.finding.elements.locator.value, "P1-DIMMA1");
  assert.equal(app.getSaveCalls(), 0);

  allow = true;
  await app.submit();
  assert.equal(app.status.textContent, nextStep);
  assert.equal(app.machine.value, "host-a");
  assert.equal(app.finding.elements.machine_id.value, "host-a");
  assert.equal(app.finding.elements.slot_label.value, "A1");
  assert.equal(app.finding.elements.locator.value, "CPU0_A1");
  assert.equal(app.finding.elements.evidence.value,
               "memtest; locator CPU0_A1; reported errors 4; failing addresses 0xABCDEF");
  assert.equal(app.finding.elements.confidence.value, 0.5);
  assert.equal(app.finding.elements.slot_label.focused, true);
  assert.equal(app.getSaveCalls(), 0);
  assert.equal(requests.length, 2);
  assert.deepEqual(requests.map(([url, method]) => [url, method]),
                   [["/hub/api/memtest", "POST"], ["/hub/api/memtest", "POST"]]);
});

test("unresolved and wrong-board responses never confirm, overwrite, or save", async () => {
  const existing = { machine_id: "host-b", slot_label: "A1", locator: "P1-DIMMA1",
                     evidence: "existing host-b draft", confidence: "0.4" };
  const cases = [
    ["address-only", "Memtest86+\nFailing Address: 0xABCDEF",
     "No unique locator. Check EDAC or the BMC event log for this target and run."],
    ["multiple locators", "Memtest86+\nErrors: 4\nDIMM: CPU0_A1\nDIMM: CPU0_B1",
     "No unique locator. Check EDAC or the BMC event log for this target and run."],
    ["zero errors", "Memtest86+\nErrors: 0\nDIMM: CPU0_A1",
     "Collect an explicit nonzero error count or failing address."],
    ["missing locator", "Memtest86+\nErrors: 4\nDIMM: unknown",
     "No unique locator. Check EDAC or the BMC event log for this target and run."],
    ["wrong board", "Memtest86+\nErrors: 4\nFailing Address: 0xABCDEF\nDIMM: CPU0_A1",
     "No exact reviewed map match. Verify the target and locator."],
  ];
  for (const [label, transcript, nextStep] of cases) {
    const app = mountMemtest({
      transcript,
      initialDraft: existing,
      confirm: () => true,
      fetch: async (url) => {
        assert.equal(url, "/hub/api/memtest");
        return { ok: true, json: async () => ({ draft: null, next_step: nextStep }) };
      },
    });
    await app.document.ready();
    await app.submit();
    assert.equal(app.status.textContent, nextStep, label);
    assert.equal(app.getConfirmCalls(), 0, label);
    assert.equal(app.getSaveCalls(), 0, label);
    assert.equal(app.machine.value, "host-b", label);
    assert.equal(app.finding.elements.slot_label.value, "A1", label);
    assert.equal(app.finding.elements.locator.value, "P1-DIMMA1", label);
  }
});

test("stale response after form input change is ignored", async () => {
  const existing = { machine_id: "host-b", slot_label: "A1", locator: "P1-DIMMA1",
                     evidence: "existing host-b draft", confidence: "0.4" };
  let resolveFetch;
  const app = mountMemtest({
    initialDraft: existing,
    confirm: () => true,
    fetch: () => new Promise((resolve) => { resolveFetch = resolve; }),
  });
  await app.document.ready();
  const pending = app.submit();
  app.review.listeners.input();
  resolveFetch({
    ok: true,
    json: async () => ({
      next_step: "Review the proposed slot and evidence before recording.",
      draft: { machine_id: "host-a", slot_label: "A1", locator: "CPU0_A1",
               confidence: 0.5, evidence: "memtest; locator CPU0_A1" },
    }),
  });
  await pending;
  assert.equal(app.getConfirmCalls(), 0);
  assert.equal(app.getSaveCalls(), 0);
  assert.equal(app.machine.value, "host-b");
  assert.equal(app.finding.elements.locator.value, "P1-DIMMA1");
  assert.equal(app.status.textContent, "");
});
