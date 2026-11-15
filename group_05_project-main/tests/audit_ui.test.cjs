const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/audit.js"), "utf8");

function element() {
  return {
    textContent: "", children: [], listeners: {}, disabled: false,
    append(...items) { this.children.push(...items); },
    appendChild(item) { this.children.push(item); },
    replaceChildren() { this.children = []; },
    addEventListener(name, handler) { this.listeners[name] = handler; },
  };
}

test("activity view renders audit data as text and reports fetch failures", async () => {
  const nodes = new Map(["audit-list", "audit-status", "refresh-audit"].map((id) => [id, element()]));
  let ready;
  let result = { ok: true, json: async () => [{
    ts: "2026-11-15T12:00:00Z", action: "pulse", user: "admin",
    target: "<img src=x onerror=alert(1)>", result: "ok",
  }] };
  const document = {
    hidden: false,
    getElementById: (id) => nodes.get(id),
    createElement: () => element(),
    addEventListener: (_name, handler) => { ready = handler; },
  };
  const requests = [];
  vm.runInNewContext(script, {
    document, Date, setInterval: () => {},
    fetch: async (url, options) => { requests.push([url, options]); return result; },
  });
  ready();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests[0][0], "/api/audit?limit=25");
  assert.equal(requests[0][1].credentials, "same-origin");
  assert.equal(nodes.get("audit-list").children.length, 1);
  assert.match(nodes.get("audit-list").children[0].children[1].textContent, /<img src=x/);
  assert.equal(nodes.get("audit-status").textContent, "1 recent actions");

  result = { ok: false, status: 503 };
  await nodes.get("refresh-audit").listeners.click();
  assert.equal(nodes.get("audit-status").textContent, "Activity unavailable: HTTP 503");
  assert.equal(nodes.get("audit-list").children.length, 0);
  assert.equal(nodes.get("refresh-audit").disabled, false);
});
