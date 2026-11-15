const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/video_health.js"), "utf8");

test("video health distinguishes fresh, stale, and unavailable frames", async () => {
  const status = { textContent: "", dataset: {} };
  let ready;
  let poll;
  let response = { ok: true, json: async () => ({ ok: true, last_frame_age_s: 0.5 }) };
  const requests = [];
  const document = {
    hidden: false,
    getElementById: (id) => id === "video-health-status" ? status : null,
    addEventListener: (_event, handler) => { ready = handler; },
  };
  vm.runInNewContext(script, {
    document,
    fetch: async (url, options) => { requests.push([url, options]); return response; },
    setInterval: (handler) => { poll = handler; },
    Number,
  });
  ready();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(requests[0][0], "/api/video/health");
  assert.equal(requests[0][1].credentials, "same-origin");
  assert.match(status.textContent, /active/);

  response = { ok: true, json: async () => ({ ok: false, last_frame_age_s: null }) };
  poll();
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(status.textContent, /stale.*no frame observed/);

  response = { ok: false, status: 503 };
  poll();
  await new Promise((resolve) => setImmediate(resolve));
  assert.match(status.textContent, /unavailable.*503/);
});
