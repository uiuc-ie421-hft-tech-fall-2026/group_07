const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

test("rack shortcuts include only servers needing attention", () => {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  const context = vm.createContext({ document: { addEventListener() {} } });
  vm.runInContext(source, context);
  const entries = context.rackAlertEntries({ servers: [
    { name: "healthy", state: "ok" },
    { name: "x9-lab", state: "attention", attention: ["VBAT warning"] },
    { name: "offline", state: "unreachable" },
    { name: "critical", state: "attention", attention: ["Fan fault"] },
  ] });
  assert.deepEqual(Array.from(entries, ({ name, tone, label }) => ({ name, tone, label })), [
    { name: "x9-lab", tone: "warn", label: "Warning" },
    { name: "offline", tone: "fault", label: "Unreachable" },
    { name: "critical", tone: "fault", label: "Error" },
  ]);
});
