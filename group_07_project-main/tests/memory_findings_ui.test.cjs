const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/memory_findings_ui.js"), "utf8");

function harness(values, findings) {
  const button = { disabled: false };
  const form = Object.assign(element("form"), {
    elements: { machine_id: { value: values.machine_id }, slot_label: { value: values.slot_label },
                locator: { value: values.locator || "" },
                evidence: { value: values.evidence }, confidence: { value: values.confidence } },
    resetCalled: false,
    querySelector() { return button; },
    reset() { this.resetCalled = true; },
  });
  const nodes = { "memory-finding-form": form, "memory-finding-status": element(),
                  "memory-finding-latest": element(), "memory-finding-history": element("ul"),
                  "memory-slot-list": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, {
    document, Number, Array, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url.endsWith("/history") ? { findings } : {} };
    },
  });
  return { button, form, nodes, calls, document };
}

test("memory form submits attributed evidence and renders history as text", async () => {
  const findings = [
    { machine_id: "target-01", slot_label: "A1", evidence: ["older"], confidence: 0.4,
      recorded_at: "2026-11-15T10:00:00Z", recorded_by: "admin",
      resolved: { note: "Reseated <b>", resolved_at: "2026-11-15T11:00:00Z", resolved_by: "admin" } },
    { machine_id: "target-01", slot_label: "A2", locator: "mc0/dimm2", evidence: ["<img src=x onerror=alert(1)>"], confidence: 0.8,
      recorded_at: "2026-11-15T12:00:00Z", recorded_by: "admin" },
  ];
  const h = harness({ machine_id: "target-01", slot_label: "A2", locator: "mc0/dimm2",
                      evidence: "rescue-edac: mc0/dimm0 corrected=7", confidence: "0.7" }, findings);
  await h.document.ready();
  await settle();
  assert.equal(h.calls[0][0], "/api/diagnostics/memory/history");
  assert.match(h.nodes["memory-finding-latest"].textContent, /A2.*<img src=x/);
  const history = h.nodes["memory-finding-history"];
  assert.equal(history.children.length, 2);
  assert.match(text(history.children[0]), /A2.*confidence 0\.80.*2026-11-15T12:00:00Z.*<img src=x/);
  assert.match(text(history.children[0]), /Source locator: mc0\/dimm2/);
  assert.equal(history.children[0].dataset.tone, "fault");
  // The resolved finding shows who closed it and why, and offers nothing to do.
  assert.equal(history.children[1].dataset.tone, "ok");
  assert.match(text(history.children[1]), /Resolved 2026-11-15T11:00:00Z by admin: Reseated <b>/);
  assert.equal(history.children[1].children.some((child) => child.tag === "form"), false);
  assert.match(h.nodes["memory-finding-latest"].textContent, /1 open of 2 recorded/);
  const slots = h.nodes["memory-slot-list"];
  assert.equal(slots.children.length, 2);
  assert.equal(slots.children[0].dataset.tone, "ok");
  assert.equal(slots.children[1].dataset.tone, "fault");
  assert.match(text(slots.children[1]), /target-01 · A2.*Open finding/);

  // The open one can be closed with a note.
  const resolve = history.children[0].children.find((child) => child.tag === "form");
  const [note, button] = resolve.children;
  await resolve.listeners.submit({ preventDefault() {} });
  assert.equal(h.calls.length, 1, "an empty note sends nothing");
  note.value = "  Replaced DIMM  ";
  await resolve.listeners.submit({ preventDefault() {} });
  assert.equal(h.calls[1][0], "/api/diagnostics/memory/resolve");
  assert.deepEqual(JSON.parse(h.calls[1][1].body),
                   { machine_id: "target-01", slot_label: "A2", note: "Replaced DIMM" });
  assert.equal(button.disabled, true);
  assert.equal(h.calls[2][0], "/api/diagnostics/memory/history");
  h.calls.length = 1;
  h.document.events.length = 0;

  let prevented = false;
  await h.form.listeners.submit({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(h.calls[1][0], "/api/diagnostics/memory");
  assert.equal(h.calls[1][1].credentials, "same-origin");
  const payload = JSON.parse(h.calls[1][1].body);
  assert.equal(payload.machine_id, "target-01");
  assert.equal(payload.locator, "mc0/dimm2");
  assert.deepEqual(payload.actionable, []);
  assert.equal(payload.confidence, 0.7);
  assert.equal(h.form.resetCalled, true);
  assert.equal(h.button.disabled, false);
  assert.equal(h.nodes["memory-finding-status"].dataset.tone, "ok");
  assert.deepEqual(h.document.events.map((event) => event.type), ["console:refresh"]);
});

test("slot view uses the newest state for each machine and label", async () => {
  const findings = [
    { machine_id: "target-01", slot_label: "A2", resolved: { note: "old" } },
    { machine_id: "target-02", slot_label: "A2" },
    { machine_id: "target-01", slot_label: "A2" },
  ];
  const h = harness({ machine_id: "", slot_label: "", evidence: "", confidence: "" }, findings);
  await h.document.ready();
  await settle();
  const slots = h.nodes["memory-slot-list"];
  assert.equal(slots.children.length, 2);
  assert.equal(slots.children[0].dataset.tone, "fault");
  assert.match(text(slots.children[0]), /target-01 · A2/);
  assert.match(text(slots.children[1]), /target-02 · A2/);
});

test("memory form refuses an out-of-range confidence without calling the API", async () => {
  const h = harness({ machine_id: "target-01", slot_label: "A2", evidence: "note", confidence: "1.5" }, []);
  await h.document.ready();
  await settle();
  assert.match(h.nodes["memory-finding-latest"].textContent, /none recorded/);
  await h.form.listeners.submit({ preventDefault() {} });
  assert.equal(h.calls.length, 1);
  assert.equal(h.nodes["memory-finding-status"].dataset.tone, "fault");
});
