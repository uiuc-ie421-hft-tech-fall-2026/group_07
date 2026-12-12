const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/component_map_ui.js"), "utf8");

async function run(map, findings = []) {
  const nodes = { "component-map-machine": element("input"), "component-map-load": element("button"),
                  "component-map-status": element(), "component-map-list": element("ul"),
                  "component-map-diagram": element() };
  nodes["component-map-machine"].value = "target-01";
  const document = documentDouble(nodes, { createElementNS: (_ns, tag) => element(tag) });
  const calls = [];
  vm.runInNewContext(script, { document, encodeURIComponent, fetch: async (url, options) => {
    calls.push([url, options]);
    if (url.startsWith("/api/component-map/"))
      return { ok: !!map, status: map ? 200 : 404, json: async () => map };
    return { ok: true, json: async () => ({ findings }) };
  } });
  await document.ready();
  await nodes["component-map-load"].listeners.click();
  return { nodes, calls };
}

test("missing map explicitly leaves physical locations unverified", async () => {
  const { nodes, calls } = await run(null);
  assert.match(nodes["component-map-status"].textContent, /Physical FRU locations are unverified/);
  assert.equal(nodes["component-map-list"].children.length, 0);
  assert.equal(nodes["component-map-diagram"].children.length, 0);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][1].credentials, "same-origin");
});

test("only exact open finding identity highlights a reviewed FRU", async () => {
  const map = { machine_id: "target-01", model: "board", reviewed_source: "manual",
    frus: [{ id: "dimm-a2", label: "DIMM A2", slot_label: "A2", source_locator: "mc0/dimm2",
             region: { x: 120, y: 300, width: 80, height: 240 } },
           { id: "dimm-b1", label: "DIMM B1", slot_label: "B1", source_locator: "mc0/dimm3" }] };
  const findings = [{ machine_id: "target-01", slot_label: "A2", locator: "mc0/dimm2" },
    { machine_id: "target-01", slot_label: "B1", locator: "mc0/dimm2" }];
  const { nodes, calls } = await run(map, findings);
  assert.equal(nodes["component-map-list"].children[0].dataset.tone, "fault");
  assert.equal(nodes["component-map-list"].children[1].dataset.tone, "unknown");
  assert.match(text(nodes["component-map-list"]), /DIMM A2.*Open finding/);
  assert.match(nodes["component-map-status"].textContent, /not proof of a failed physical part/);
  assert.equal(nodes["component-map-diagram"].children[0].tag, "svg");
  assert.equal(nodes["component-map-diagram"].children[0].children[0].children[0].attributes.class,
               "component-map-region fault");
  assert.equal(calls[1][0], "/api/diagnostics/memory/history");
});
