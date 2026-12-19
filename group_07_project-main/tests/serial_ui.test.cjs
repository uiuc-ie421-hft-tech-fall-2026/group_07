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
  await settle();
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 6623 }, access: "control" });
  finish({ ok: true, json: () => ({ screen: "private" }) });
  await pending;
  assert.equal(nodes["serial-screen"].textContent, "");
  assert.equal(nodes["serial-panel"].open, false);
  window.serialPanel.select({ name: "b", host: "two", endpoint: { ipmi_port: 623 }, access: "read" });
  assert.ok(nodes["serial-controls"].hidden);
});

test("selection changed in confirmation sends no serial input", async () => {
  const script = fs.readFileSync(require.resolve("../web/serial.js"), "utf8");
  const nodes = Object.fromEntries([...script.matchAll(/"(serial-[a-z-]+)"/g)].map(m => [m[1], element()]));
  const calls = [];
  const window = { confirm: () => {
    window.serialPanel.select({ name: "b", host: "two", endpoint: { ipmi_port: 623 }, access: "control" });
    return true;
  } };
  const fetch = async (url) => {
    calls.push(url);
    if (url === "/api/auth/me") return { ok: true, json: () => ({ role: "operator" }) };
    throw Error("input crossed target selection");
  };
  vm.runInNewContext(script, { document: documentDouble(nodes), window, fetch });
  await settle();
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 623 }, access: "control" });
  await nodes["serial-send-key"].listeners.click();
  assert.equal(nodes["serial-panel"].open, false);
  assert.deepEqual(calls, ["/api/auth/me"]);
});

test("revoked role after panel open sends no serial input", async () => {
  const script = fs.readFileSync(require.resolve("../web/serial.js"), "utf8");
  const nodes = Object.fromEntries([...script.matchAll(/"(serial-[a-z-]+)"/g)].map(m => [m[1], element()]));
  const calls = [];
  let role = "operator";
  const fetch = async (url) => {
    calls.push(url);
    if (url === "/api/auth/me") return { ok: true, json: () => ({ role }) };
    throw Error("revoked input reached serial endpoint");
  };
  const window = { confirm: () => true };
  vm.runInNewContext(script, { document: documentDouble(nodes), window, fetch });
  await settle();
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 623 }, access: "control" });
  role = "viewer";
  await nodes["serial-send-key"].listeners.click();
  assert.equal(nodes["serial-status"].textContent, "Operator role required");
  assert.ok(nodes["serial-controls"].hidden);
  assert.deepEqual(calls, ["/api/auth/me", "/api/auth/me"]);
});

test("late output from A never paints B and truncation is explicit", async () => {
  const script = fs.readFileSync(require.resolve("../web/serial.js"), "utf8");
  const nodes = Object.fromEntries([...script.matchAll(/"(serial-[a-z-]+)"/g)].map(m => [m[1], element()]));
  let finishA;
  const fetch = async (url) => {
    if (url === "/api/auth/me") return { ok: true, json: () => ({ role: "operator" }) };
    if (url === "/hub/api/bmc/a/serial") return new Promise(resolve => { finishA = resolve; });
    assert.equal(url, "/hub/api/bmc/b/serial");
    return { ok: true, json: () => ({ screen: "B screen", text: "B text", truncated: true }) };
  };
  const window = { confirm: () => true };
  vm.runInNewContext(script, { document: documentDouble(nodes), window, fetch });
  await settle();
  window.serialPanel.select({ name: "a", host: "one", endpoint: { ipmi_port: 623 }, access: "read" });
  const pending = nodes["serial-read"].listeners.click();
  window.serialPanel.select({ name: "b", host: "two", endpoint: { ipmi_port: 623 }, access: "read" });
  finishA({ ok: true, json: () => ({ screen: "A private", text: "A text" }) });
  await pending;
  assert.equal(nodes["serial-screen"].textContent, "");
  await nodes["serial-read"].listeners.click();
  assert.equal(nodes["serial-screen"].textContent, "B screen");
  assert.equal(nodes["serial-log"].textContent, "B text");
  assert.match(nodes["serial-status"].textContent, /truncated/);
});
