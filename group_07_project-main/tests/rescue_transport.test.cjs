const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

for (const [label, metadata] of [
  ["NFS", { recorded_by: "rescue_nfs" }],
  ["iSCSI transfer", { recorded_by: "rescue_iscsi", transport: "rescue_iscsi" }],
]) {
  test("inventory, EDAC and clock display " + label, async () => {
    const record = { machine_id: "fixture", observed_at: "2026-12-01T10:50:00Z", ...metadata };
    const edac = { ...record, source: "linux_edac", controllers: [], status: "unavailable" };
    const nodes = {
      "inventory-import-form": element("form"), "inventory-machines": element("ul"), "inventory-status": element(),
      "clock-observation-refresh": element("button"), "clock-observation-status": element(),
      "clock-observation-list": element("ul"), "edac-draft-status": element(), "edac-load-latest": element("button"),
      "memory-finding-form": element("form"), "edac-browse-imported": element("button"), "edac-imported-list": element("ul"),
      "edac-draft-form": Object.assign(element("form"), { elements: { snapshot: { value: "" } } }),
    };
    const data = {
      "/api/inventory": { machines: [{ ...record, source: "linux_dmi" }] },
      "/hub/api/servers": { servers: [] },
      "/api/diagnostics/clock/latest": { ...record, source: "linux_ptp_sysfs", clocks: [] },
      "/api/diagnostics/edac/latest": edac,
      "/api/diagnostics/edac/history": { observations: [edac] },
    };
    const document = documentDouble(nodes);
    const context = vm.createContext({ document, fetch: async url => ({ ok: true, json: async () => data[url] }) });
    for (const name of ["inventory_ui", "edac_finding", "clock_observations_ui"]) {
      vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name + ".js"), "utf8"), context);
    }
    await document.ready();
    await settle();
    for (const button of ["edac-load-latest", "edac-browse-imported", "clock-observation-refresh"]) {
      await nodes[button].listeners.click();
      if (button === "edac-load-latest") assert.ok(text(nodes["edac-draft-status"]).includes(label));
    }
    for (const id of ["inventory-machines", "edac-imported-list", "clock-observation-status"]) {
      assert.ok(text(nodes[id]).includes(label), id);
    }
  });
}
