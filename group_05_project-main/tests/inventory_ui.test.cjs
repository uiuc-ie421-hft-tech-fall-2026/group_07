const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/inventory_ui.js"), "utf8");

test("reviewed inventory form imports JSON and renders machine identity as text", async () => {
  const button = { disabled: false };
  const snapshot = { machine_id: "target-01", source: "linux_dmi",
                     observed_at: "2026-11-15T12:00:00Z", status: "observed",
                     system: { product: "<img src=x>" }, board: {}, bios: {} };
  const form = {
    elements: { snapshot: { value: JSON.stringify(snapshot) } }, handlers: {}, resetCalled: false,
    addEventListener(name, handler) { this.handlers[name] = handler; },
    querySelector() { return button; }, reset() { this.resetCalled = true; },
  };
  const status = { textContent: "" };
  const list = { children: [], replaceChildren() { this.children = []; },
                 appendChild(item) { this.children.push(item); } };
  const nodes = { "inventory-import-form": form, "inventory-status": status, "inventory-machines": list };
  let ready;
  const calls = [];
  const document = { getElementById: (id) => nodes[id], createElement: () => ({ textContent: "" }),
                     addEventListener: (_event, callback) => { ready = callback; } };
  vm.runInNewContext(script, { document, JSON, Array,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [snapshot] } : snapshot };
    },
  });
  ready();
  await new Promise((resolve) => setImmediate(resolve));
  await form.handlers.submit({ preventDefault() {} });
  assert.equal(calls[1][0], "/api/inventory/manual");
  assert.equal(calls[1][1].credentials, "same-origin");
  assert.equal(JSON.parse(calls[1][1].body).machine_id, "target-01");
  assert.match(list.children[0].textContent, /<img src=x>/);
  assert.equal(form.resetCalled, true);
  assert.equal(button.disabled, false);
});
