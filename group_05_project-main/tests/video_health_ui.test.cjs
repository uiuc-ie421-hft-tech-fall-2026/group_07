const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/video_health.js"), "utf8");

test("video health reads the shared observation and makes no requests", () => {
  const status = { textContent: "", dataset: {} };
  const listeners = {};
  const document = {
    getElementById: (id) => id === "video-health-status" ? status : null,
    addEventListener: (name, handler) => { listeners[name] = handler; },
  };
  const requests = [];
  vm.runInNewContext(script, { document, Number, fetch: (url) => { requests.push(url); }, setInterval() {} });
  listeners.DOMContentLoaded();
  const publish = (observation) => listeners["console:status"]({ detail: { observation } });

  publish({ video_health: { ok: true, last_frame_age_s: 0.5 } });
  assert.match(status.textContent, /active.*0\.5s ago/);
  assert.equal(status.dataset.health, "active");

  publish({ video_health: { ok: false, last_frame_age_s: null } });
  assert.match(status.textContent, /stale.*no frame observed/);
  assert.equal(status.dataset.health, "stale");

  publish(null);
  assert.match(status.textContent, /unavailable/);
  assert.equal(status.dataset.health, "unknown");
  assert.deepEqual(requests, []);
});
