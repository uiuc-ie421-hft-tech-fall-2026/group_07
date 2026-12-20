const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, documentDouble, settle } = require("./dom_double.cjs");

const script = fs.readFileSync(path.join(__dirname, "../web/diagnostic_run_ui.js"), "utf8");

test("diagnostic snapshot needs an operator click and names unavailable sources", async () => {
  const nodes = { "diagnostic-run-server": element("select"),
                  "diagnostic-run-start": element("button"),
                  "diagnostic-run-status": element(), "diagnostic-run-sources": element("ul"),
                  "diagnostic-run-detail": element("details"), "diagnostic-run-json": element("pre") };
  const calls = [];
  const document = documentDouble(nodes);
  vm.runInNewContext(script, { document, fetch: async (url, options) => {
    calls.push([url, options]);
    const value = url.endsWith("/servers") ? { servers: [{ name: "x9" }] } :
      options?.method === "POST" ? { run: { server: "x9", recorded_by: "operator", sources: {
        overview: { status: "observed" }, inventory: { status: "unavailable", detail: "No FRU" } } } } :
      { run: null };
    return { ok: true, json: async () => value };
  } });
  await document.ready();
  await settle();
  assert.equal(calls.length, 2);
  assert.equal(nodes["diagnostic-run-start"].disabled, false);
  nodes["diagnostic-run-server"].value = "x9";
  await nodes["diagnostic-run-start"].listeners.click();
  assert.equal(calls[2][0], "/hub/api/diagnostic-run");
  assert.equal(JSON.parse(calls[2][1].body).server, "x9");
  assert.match(nodes["diagnostic-run-status"].textContent, /recorded evidence only/);
  assert.match(nodes["diagnostic-run-sources"].children[1].textContent, /inventory: unavailable.*No FRU/);
  assert.equal(nodes["diagnostic-run-detail"].hidden, false);
  assert.match(nodes["diagnostic-run-json"].textContent, /"verification"|"overview"/);
});

test("named console rejects another machine's latest, delayed and missing-target evidence", async () => {
  const ids = ["server", "start", "status", "sources", "detail", "json"];
  const nodes = Object.fromEntries(ids.map(id => ["diagnostic-run-" + id, element()]));
  const document = documentDouble(nodes);
  const location = { hash: "#console=b" };
  let follow, release;
  const pending = new Promise(resolve => { release = resolve; });
  vm.runInNewContext(script, { document, location,
    addEventListener: (type, fn) => { if (type === "hashchange") follow = fn; },
    fetch: async (url, options) => {
      if (options.method === "POST") {
        assert.equal(JSON.parse(options.body).server, "b");
        await pending;
        return { ok: true, json: async () => ({ run: { server: "b", recorded_by: "late" } }) };
      }
      const data = url.endsWith("servers") ? { servers: [{ name: "a" }, { name: "b" }] } :
        { run: { server: "a", recorded_by: "saved" } };
      return { ok: true, json: async () => data };
    },
  });
  await document.ready();
  await settle();
  const select = nodes["diagnostic-run-server"], button = nodes["diagnostic-run-start"];
  assert.equal(select.value, "b");
  assert.equal(nodes["diagnostic-run-json"].textContent, "");
  const request = button.listeners.click();
  location.hash = "#console=a";
  follow();
  release();
  await request;
  assert.match(nodes["diagnostic-run-status"].textContent, /saved/);
  assert.doesNotMatch(nodes["diagnostic-run-json"].textContent, /late/);
  location.hash = "#console=missing";
  follow();
  assert.equal(button.disabled, true);
  assert.equal(select.value, "");
  assert.equal(nodes["diagnostic-run-json"].textContent, "");
});
