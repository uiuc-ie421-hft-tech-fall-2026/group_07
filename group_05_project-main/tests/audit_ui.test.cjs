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

test("activity polls only while its tab is shown and keeps an unchanged list", async () => {
  const nodes = new Map(["audit-list", "audit-status", "refresh-audit"].map((id) => [id, element()]));
  const panel = { hidden: true };
  const listeners = {};
  const document = {
    hidden: false,
    getElementById: (id) => nodes.get(id),
    createElement: () => element(),
    querySelector: () => panel,
    addEventListener: (name, handler) => { listeners[name] = handler; },
  };
  const requests = [];
  let tick;
  const entries = [{ ts: "2026-11-15T12:00:00Z", action: "pulse", user: "admin", result: "ok" }];
  vm.runInNewContext(script, {
    document, Date, setInterval: (handler) => { tick = handler; },
    fetch: async (url) => { if (url.startsWith("/api/audit")) requests.push(url); return { ok: true, json: async () => entries }; },
  });
  listeners.DOMContentLoaded();
  tick();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests.length, 0);

  panel.hidden = false;
  listeners["console:tab"]({ detail: "activity" });
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests.length, 1);
  const first = nodes.get("audit-list").children[0];
  tick();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests.length, 2);
  assert.equal(nodes.get("audit-list").children[0], first);
  assert.equal(nodes.get("audit-status").textContent, "1 recent actions");
});

test("activity view lists the monitor's alert history as text", async () => {
  const ids = ["audit-list", "audit-status", "refresh-audit", "alert-history", "alert-history-status"];
  const withData = () => ({ ...element(), dataset: {} });
  const nodes = new Map(ids.map((id) => [id, withData()]));
  let ready;
  let alerts = { running: true, recent: [
    { event: "cleared", severity: "fault", title: "FAN4 critical", at: "2026-11-17T10:00:00Z" },
    { event: "raised", severity: "fault", title: "<b>FAN4</b> critical", detail: "BMC reports 0 RPM.", at: "2026-11-17T09:00:00Z" },
  ] };
  const document = {
    hidden: false,
    getElementById: (id) => nodes.get(id),
    createElement: () => withData(),
    addEventListener: (_name, handler) => { ready = handler; },
  };
  vm.runInNewContext(script, {
    document, Date, setInterval: () => {},
    fetch: async (url) => url === "/api/alerts"
      ? { ok: true, json: async () => alerts }
      : { ok: true, json: async () => [] },
  });
  ready();
  await new Promise((resolve) => setImmediate(resolve));
  const history = nodes.get("alert-history");
  assert.equal(history.children.length, 2);
  assert.equal(history.children[0].dataset.tone, "ok");
  assert.match(history.children[0].children[1].textContent, /^Cleared: FAN4 critical$/);
  assert.match(history.children[1].children[1].textContent, /Raised: <b>FAN4<\/b> critical · BMC reports 0 RPM\./);
  assert.equal(nodes.get("alert-history-status").textContent, "2 recent alert event(s)");

  alerts = { running: false };
  await nodes.get("refresh-audit").listeners.click();
  assert.equal(history.children.length, 0);
  assert.equal(nodes.get("alert-history-status").textContent, "The hub monitor is not running.");
});
