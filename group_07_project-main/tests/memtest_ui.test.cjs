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
