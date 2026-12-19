const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const { element, documentDouble, settle } = require("./dom_double.cjs");

test("serial panel keeps input and delayed output with the selected server", async () => {
  const script = fs.readFileSync(require.resolve("../web/serial.js"), "utf8");
  const nodes = Object.fromEntries([...script.matchAll(/"(serial-[a-z-]+)"/g)].map(m => [m[1], element()]));
  const window = { confirm: () => false };
  let finish;
  const fetch = async (url, options) => {
    if (url === "/api/auth/me") return { ok: true, json: () => ({ role: "operator" }) };
    assert.equal(url, "/hub/api/bmc/a/serial");
    assert.deepEqual(JSON.parse(options.body), { host: "one", endpoint: { ipmi_port: 623 }, key: "enter" });
    return new Promise(resolve => { finish = resolve; });
  };
  vm.runInNewContext(script, { document: documentDouble(nodes), window, fetch });
  await settle();
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 623 }, access: "control" });
  assert.equal(nodes["serial-controls"].hidden, false);
  await nodes["serial-send-key"].listeners.click();
  assert.equal(finish, undefined);
  window.confirm = () => true;
  const pending = nodes["serial-send-key"].listeners.click();
  assert.ok(nodes["serial-read"].disabled);
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 6623 }, access: "control" });
  finish({ ok: true, json: () => ({ screen: "private" }) });
  await pending;
  assert.equal(nodes["serial-screen"].textContent, "");
  assert.equal(nodes["serial-panel"].open, false);
  window.serialPanel.select({ name: "b", host: "two", endpoint: { ipmi_port: 623 }, access: "read" });
  assert.ok(nodes["serial-controls"].hidden);
});
