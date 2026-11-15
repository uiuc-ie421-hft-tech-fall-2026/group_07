const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/memory_findings_ui.js"), "utf8");

test("memory form submits attributed evidence and renders latest as text", async () => {
  const button = { disabled: false };
  const form = {
    elements: { machine_id: { value: "target-01" }, slot_label: { value: "A2" },
                evidence: { value: "rescue-edac: mc0/dimm0 corrected=7" }, confidence: { value: "0.7" } },
    handlers: {}, resetCalled: false,
    addEventListener(name, handler) { this.handlers[name] = handler; },
    querySelector() { return button; },
    reset() { this.resetCalled = true; },
  };
  const status = { textContent: "" };
  const latest = { textContent: "" };
  const nodes = { "memory-finding-form": form, "memory-finding-status": status,
                  "memory-finding-latest": latest };
  let ready;
  const calls = [];
  const document = { getElementById: (id) => nodes[id],
                     addEventListener: (_name, handler) => { ready = handler; } };
  const finding = { machine_id: "target-01", slot_label: "A2",
                    evidence: ["<img src=x onerror=alert(1)>"] };
  vm.runInNewContext(script, {
    document, Number,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url.endsWith("/latest") ? finding : {} };
    },
  });
  ready();
  await new Promise((resolve) => setImmediate(resolve));
  let prevented = false;
  await form.handlers.submit({ preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.equal(calls[1][0], "/api/diagnostics/memory");
  assert.equal(calls[1][1].credentials, "same-origin");
  const payload = JSON.parse(calls[1][1].body);
  assert.equal(payload.machine_id, "target-01");
  assert.deepEqual(payload.actionable, []);
  assert.equal(payload.confidence, 0.7);
  assert.match(latest.textContent, /<img src=x/);
  assert.equal(form.resetCalled, true);
  assert.equal(button.disabled, false);
});
