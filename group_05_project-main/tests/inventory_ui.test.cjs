const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/inventory_ui.js"), "utf8");

test("reviewed inventory form imports JSON and renders machine identity as text", async () => {
  const button = { disabled: false };
  const snapshot = { machine_id: "target-01", source: "linux_dmi",
                     observed_at: "2026-11-15T12:00:00Z", status: "observed",
                     system: { product: "<img src=x>", vendor: "Example Corp", serial: null },
                     board: { vendor: "Example", name: "Board 1" }, bios: { version: "3.4" } };
  const form = Object.assign(element("form"), {
    elements: { snapshot: { value: JSON.stringify(snapshot) } }, resetCalled: false,
    querySelector() { return button; }, reset() { this.resetCalled = true; },
  });
  const nodes = { "inventory-import-form": form, "inventory-status": element(), "inventory-machines": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [snapshot] } : snapshot };
    },
  });
  await document.ready();
  await settle();
  const list = nodes["inventory-machines"];
  const rendered = text(list.children[0]);
  assert.match(rendered, /target-01.*<img src=x>/);
  assert.match(rendered, /Vendor.*Example Corp/);
  assert.match(rendered, /Board.*Example Board 1/);
  assert.match(rendered, /BIOS.*3\.4/);
  assert.doesNotMatch(rendered, /Serial|null/);

  await form.listeners.submit({ preventDefault() {} });
  assert.equal(calls[1][0], "/api/inventory/manual");
  assert.equal(calls[1][1].credentials, "same-origin");
  assert.equal(JSON.parse(calls[1][1].body).machine_id, "target-01");
  assert.equal(form.resetCalled, true);
  assert.equal(button.disabled, false);
  assert.deepEqual(document.events.map((event) => event.type), ["console:refresh"]);
});

test("inventory form rejects JSON that is not a rescue-inventory snapshot", async () => {
  const form = Object.assign(element("form"), {
    elements: { snapshot: { value: JSON.stringify({ source: "linux_edac", machine_id: "target-01" }) } },
    querySelector() { return null; }, reset() {},
  });
  const nodes = { "inventory-import-form": form, "inventory-status": element(), "inventory-machines": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url) => { calls.push(url); return { ok: true, json: async () => ({ machines: [] }) }; } });
  await document.ready();
  await settle();
  assert.match(text(nodes["inventory-machines"]), /No reviewed inventory/);
  await form.listeners.submit({ preventDefault() {} });
  assert.match(nodes["inventory-status"].textContent, /Invalid snapshot/);
  assert.deepEqual(calls, ["/api/inventory"]);
});
