// Telemetry history graphs: series grouping and honest rendering boundaries.
// Canvas drawing itself is stubbed — what matters is what the module decides to show.
const assert = require("node:assert/strict");
const test = require("node:test");

function load() {
  delete require.cache[require.resolve("../../web/telemetry_graphs.js")];
  require("../../web/telemetry_graphs.js");
  return globalThis.kvmTelemetryGraphs;
}

test("vitals, temperatures and fans group into their own charts", () => {
  const graphs = load();
  const payload = { series: {
    "cpu.percent": [[1000, 10], [1060, 20]],
    "mem.percent": [[1000, 30]],
    "disk.percent": [[1000, 40]],
    "temp.CPU1 Temp": [[1000, 41], [1060, 42]],
    "temp.System Temp": [[1000, 30]],
    "fan.FAN1": [[1000, 4200]],
    "fan.FAN2": [[1000, 4100]],
  } };
  const groups = graphs.groupSeries(payload);
  assert.equal(groups.os.length, 3);
  assert.equal(groups.temps.length, 2);
  assert.equal(groups.fans.length, 2);
  assert.equal(groups.os[0].label, "cpu");
  assert.equal(groups.temps[0].label, "CPU1 Temp");
});

test("non-numeric and malformed points are filtered out", () => {
  const graphs = load();
  const payload = { series: {
    "cpu.percent": [[1000, 10], [null, 5], [1001, "x"], "junk", [1002, NaN]],
  } };
  const groups = graphs.groupSeries(payload);
  assert.equal(groups.os.length, 1);
  assert.deepEqual(groups.os[0].points, [[1000, 10]]);
});

test("empty series produce no chart entries", () => {
  const graphs = load();
  const groups = graphs.groupSeries({ series: { "temp.X": [], other: "not-a-list" } });
  assert.equal(groups.os.length + groups.temps.length + groups.fans.length, 0);
});

test("renderInto builds one block per populated group and a note when empty", () => {
  const graphs = load();
  const children = [];
  const container = {
    appended: [],
    replaceChildren() { this.appended = []; children.length = 0; },
    appendChild(node) { this.appended.push(node); },
  };
  // renderInto uses document.createElement; provide a minimal fake document.
  const fakeCanvas = { width: 0, height: 0, getContext: () => null, className: "" };
  global.document = {
    createElement(tag) {
      if (tag === "canvas") return { ...fakeCanvas, style: {}, appendChild() {}, getContext: () => null };
      return { className: "", textContent: "", style: {}, children: [],
        appendChild(...nodes) { this.children.push(...nodes); } };
    },
    createTextNode(text) { return { text }; },
  };
  try {
    const any = graphs.renderInto(container, { series: { "fan.FAN1": [[1000, 4000]] } });
    assert.equal(any, true);
    assert.equal(container.appended.length, 1);   // fans only: one chart block
    const none = graphs.renderInto(container, { series: {} });
    assert.equal(none, false);
  } finally {
    delete global.document;
  }
});
