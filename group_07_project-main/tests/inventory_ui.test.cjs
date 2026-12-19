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
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [snapshot] }
        : url === "/hub/api/servers" ? { servers: [] } : snapshot };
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
  assert.equal(calls[2][0], "/api/inventory/manual");
  assert.equal(calls[2][1].credentials, "same-origin");
  assert.equal(JSON.parse(calls[2][1].body).machine_id, "target-01");
  assert.equal(form.resetCalled, true);
  assert.equal(button.disabled, false);
  assert.deepEqual(document.events.map((event) => event.type), ["console:refresh"]);
});

test("linked inventory offers a read-only BMC comparison and shows conflicts", async () => {
  const form = Object.assign(element("form"), { elements: {}, querySelector() { return null; } });
  const nodes = { "inventory-import-form": form, "inventory-status": element(),
                  "inventory-machines": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  const machine = { machine_id: "target-01", system: { product: "Server", serial: "DMI-1" } };
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url, options) => {
      calls.push([url, options]);
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [machine] }
        : url === "/hub/api/servers" ? { servers: [{ name: "x9-lab", inventory_id: "target-01" }] }
        : { fields: { serial: { value: "DMI-1", source: "linux_dmi", bmc: "FRU-2", conflict: true } },
            field_provenance: { serial: {
              dmi: { value: "DMI-1", source: "linux_dmi", observed_at: "2026-12-01T10:00:00Z",
                     recorded_at: "2026-12-01T10:02:00Z" },
              bmc: { value: "FRU-2", source: "bmc_fru", observed_at: "2026-12-01T10:03:00Z" } } } } };
    },
  });
  await document.ready();
  await settle();
  const item = nodes["inventory-machines"].children[0];
  const compare = item.children.find((child) => child.tag === "button");
  assert.match(compare.textContent, /Compare with BMC x9-lab/);
  await compare.listeners.click();
  assert.equal(calls[2][0], "/hub/api/inventory/merged/x9-lab");
  assert.match(text(item), /conflict with BMC: FRU-2/);
  assert.match(text(item), /DMI observed 2026-12-01T10:00:00Z/);
  assert.match(text(item), /DMI recorded 2026-12-01T10:02:00Z/);
  assert.match(text(item), /BMC observed 2026-12-01T10:03:00Z/);
  assert.equal(compare.disabled, false);
});

test("BMC inventory remains readable with no rescue snapshot", async () => {
  const form = Object.assign(element("form"), { elements: {}, querySelector() { return null; } });
  const nodes = { "inventory-import-form": form, "inventory-status": element(),
                  "inventory-machines": element("ul"), "inventory-bmc": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url) => {
      calls.push(url);
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [] }
        : url === "/hub/api/servers" ? { servers: [{ name: "x9-lab" }] }
        : { bmc: { firmware: "3.19" }, fru: { "Board Product": "X9" } } };
    },
  });
  await document.ready();
  await settle();
  assert.match(text(nodes["inventory-machines"]), /No reviewed inventory/);
  const item = nodes["inventory-bmc"].children[0];
  await item.children[0].listeners.click();
  assert.equal(calls[2], "/hub/api/inventory/bmc/x9-lab");
  assert.match(text(item), /BMC firmware.*3\.19/);
  assert.match(text(item), /Board Product.*X9/);
  await item.children[2].listeners.click();
  assert.equal(calls[3], "/hub/api/inventory/candidates/x9-lab");
  assert.match(text(item), /No reviewed rescue snapshots to compare/);
});

test("unlinked BMC offers identity evidence without silently linking a snapshot", async () => {
  const form = Object.assign(element("form"), { elements: {}, querySelector() { return null; } });
  const nodes = { "inventory-import-form": form, "inventory-status": element(),
                  "inventory-machines": element("ul"), "inventory-bmc": element("ul") };
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url) => ({ ok: true, json: async () => url === "/api/inventory"
      ? { machines: [{ machine_id: "target-01", system: { product: "X9" } }] }
      : url === "/hub/api/servers" ? { servers: [{ name: "x9-lab" }] }
      : { candidates: [{ machine_id: "target-01", status: "conflict",
        fields: { serial: { dmi: "DMI-1", bmc: "FRU-2", conflict: true } } }] } }),
  });
  await document.ready();
  await settle();
  const item = nodes["inventory-bmc"].children[0];
  await item.children[2].listeners.click();
  assert.match(text(item), /target-01: conflict/);
  assert.match(text(item), /DMI DMI-1, BMC FRU-2 \(conflict\)/);
  assert.match(text(item), /before setting inventory_id/);
});

test("duplicated inventory_id stays unresolved instead of offering two comparisons", async () => {
  const form = Object.assign(element("form"), { elements: {}, querySelector() { return null; } });
  const nodes = { "inventory-import-form": form, "inventory-status": element(),
                  "inventory-machines": element("ul"), "inventory-bmc": element("ul") };
  const calls = [];
  const document = documentDouble(nodes);
  const machine = { machine_id: "target-01", observed_at: "2026-12-01T10:00:00Z",
                    system: { product: "Server" } };
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url) => {
      calls.push(url);
      return { ok: true, json: async () => url === "/api/inventory" ? { machines: [machine] }
        : { servers: [{ name: "x9-lab", inventory_id: "target-01" },
                      { name: "twin-lab", inventory_id: "target-01" }] } };
    },
  });
  await document.ready();
  await settle();
  const item = nodes["inventory-machines"].children[0];
  assert.equal(item.children.filter((child) => child.tag === "button").length, 0);
  assert.match(text(item), /multiple BMC targets \(x9-lab, twin-lab\)/);
  assert.match(text(item), /exactly one explicit server link/);
  assert.match(text(nodes["inventory-bmc"]), /duplicated across BMC targets/);
  assert.deepEqual(calls, ["/api/inventory", "/hub/api/servers"]);
});

test("candidate review explains ambiguous and unresolved duplicates with timestamps", async () => {
  const form = Object.assign(element("form"), { elements: {}, querySelector() { return null; } });
  const nodes = { "inventory-import-form": form, "inventory-status": element(),
                  "inventory-machines": element("ul"), "inventory-bmc": element("ul") };
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, JSON, Array, CustomEvent: CustomEventDouble,
    fetch: async (url) => ({ ok: true, json: async () => url === "/api/inventory"
      ? { machines: [{ machine_id: "target-a", system: { product: "Shared System" } }] }
      : url === "/hub/api/servers" ? { servers: [{ name: "x9-lab" }] }
      : { candidates: [
        { machine_id: "target-a", status: "ambiguous", duplicate_identity: ["serial"],
          observed_at: "2026-12-01T10:00:00Z", recorded_at: "2026-12-01T10:02:00Z",
          fields: { serial: { dmi: "SN-1", bmc: "SN-1", conflict: false } },
          field_provenance: { serial: { dmi: { observed_at: "2026-12-01T10:00:00Z",
                                               recorded_at: "2026-12-01T10:02:00Z" } } } },
        { machine_id: "target-conflict", status: "conflict", duplicate_identity: ["serial"],
          conflicts: ["model"],
          fields: { model: { dmi: "Shared System", bmc: "Other System", conflict: true } } },
        { machine_id: "target-copy", status: "unresolved", duplicate_id: true,
          duplicate_id_conflicts: ["serial"], fields: {} }] } }),
  });
  await document.ready();
  await settle();
  const item = nodes["inventory-bmc"].children[0];
  await item.children[2].listeners.click();
  const rendered = text(item);
  assert.match(rendered, /target-a: ambiguous/);
  assert.match(rendered, /another snapshot claims the same unique identity/);
  assert.match(rendered, /snapshot observed 2026-12-01T10:00:00Z/);
  assert.match(rendered, /DMI observed 2026-12-01T10:00:00Z/);
  assert.match(rendered, /target-conflict: conflict[\s\S]*another snapshot claims the same unique identity/);
  assert.match(rendered, /target-copy: unresolved/);
  assert.match(rendered, /records with this machine ID disagree/);
  assert.match(rendered, /No automatic link was made/);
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
