const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const view = require("../web/thermal_camera.js");
const SOURCE = fs.readFileSync(path.join(__dirname, "../web/thermal_camera.js"), "utf8");
const IDS = ["thermal-camera-meta", "thermal-camera-source", "thermal-camera-note", "thermal-camera-stage",
  "thermal-camera-image", "thermal-camera-boxes", "thermal-camera-hottest", "thermal-camera-scale-min",
  "thermal-camera-scale-max", "thermal-camera-summary", "thermal-camera-regions", "thermal-camera-snapshot",
  "thermal-camera-snapshot-status", "thermal-camera-snapshots"];

const READING = {
  observed_at: "2026-12-15T12:00:01Z", stale: false, error: null, source: "fake", min_c: 26.9, max_c: 91.2,
  mean_c: 31.4, width: 64, height: 48, hottest: { x: 44, y: 14, fx: 0.7, fy: 0.3, c: 91.2 },
  scale: { min_c: 26.9, max_c: 91.2 },
  regions: [
    { name: "cpu1", x: 0.6, y: 0.2, w: 0.25, h: 0.25, warn_c: 80, crit_c: 90, min_c: 28, max_c: 91.2, mean_c: 47,
      state: "critical" },
    { name: "psu", x: 0, y: 0.6, w: 0.3, h: 0.4, warn_c: 60, crit_c: null, min_c: 27, max_c: 27.9, mean_c: 27.3,
      state: "ok" },
  ],
  alerts: [{ region: "cpu1", severity: "critical", max_c: 91.2, threshold_c: 90 }],
};

test("view helpers format temperatures, boxes, tones and the summary", () => {
  assert.equal(view.formatC(91.24), "91.2 °C");
  assert.equal(view.formatC(null), "–");
  assert.deepEqual(view.boxStyle({ x: 0.6, y: 0.2, w: 0.25, h: 0.25 }),
    { left: "60.00%", top: "20.00%", width: "25.00%", height: "25.00%" });
  assert.equal(view.percent(1.7), "100.00%");
  assert.equal(view.tone("critical"), "fault");
  assert.equal(view.tone("warning"), "warn");
  assert.equal(view.tone("ok"), "ok");
  assert.equal(view.regionLabel(READING.regions[0]), "cpu1 91.2 °C");
  assert.match(view.regionDetail(READING.regions[0]), /warning at 80\.0 °C, critical at 90\.0 °C/);
  assert.equal(view.summary(READING), "Hottest 91.2 °C at 70% across, 30% down. 1 region over threshold: cpu1.");
  assert.equal(view.summary({ ...READING, alerts: [] }), "Hottest 91.2 °C at 70% across, 30% down. Every region is within its thresholds.");
  assert.match(view.summary({ stale: true, error: "the camera stream ended" }), /not sent a fresh frame: the camera stream ended/);
  assert.equal(view.summary(null), "No frame from the camera yet.");
  assert.equal(view.pollDelay({ fps: 2 }), 1000);
  assert.equal(view.pollDelay({ fps: 0.5 }), 2000);
  assert.equal(view.canSnapshot("operator"), true);
  assert.equal(view.canSnapshot("admin"), true);
  assert.equal(view.canSnapshot("viewer"), false);
  assert.match(view.snapshotError(403), /operator or admin/);
  assert.match(view.snapshotError(429), /try again/);
  assert.equal(view.snapshotLine({ id: "x", saved_at: "2026-12-15T12:00:02Z", max_c: 91.2, alerts: ["cpu1"] }),
    "2026-12-15T12:00:02Z · max 91.2 °C · over threshold: cpu1");
});

const reply = (status, body) => ({ ok: status === 200, status, json: async () => body });

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, resolve, reject };
}

async function flush() {
  for (let index = 0; index < 4; index += 1) await settle();
}

function start({ statusReply, role = "operator", fetchImpl }) {
  const nodes = Object.fromEntries(IDS.map((id) => [id, element(id === "thermal-camera-snapshots" ? "ul" : "div")]));
  nodes["thermal-camera-hottest"].hidden = true;
  const tab = element("button");
  tab.hidden = true;
  const document = documentDouble(nodes, {
    querySelector: (selector) => selector === '[data-tab-button="thermal-camera"]' ? tab : null,
  });
  const requests = [];
  const timers = [];
  vm.runInNewContext(SOURCE, {
    document,
    setTimeout: (fn, ms) => { timers.push(ms); return timers.length; },
    clearTimeout: () => {},
    Date,
    encodeURIComponent,
    fetch: async (url, options) => {
      requests.push([url, (options && options.method) || "GET", options && options.body]);
      const custom = fetchImpl ? await fetchImpl(url, options) : undefined;
      if (custom !== undefined) return custom;
      if (url === "/api/thermal-camera/status") return statusReply;
      if (url === "/api/auth/me") return reply(200, { user: "u", role });
      if (url === "/api/thermal-camera/reading") return reply(200, READING);
      if (url === "/api/thermal-camera/snapshots") {
        return reply(200, { snapshots: [{ id: "20261215T120002Z-ab12", saved_at: "2026-12-15T12:00:02Z", max_c: 91.2, alerts: ["cpu1"] }] });
      }
      if (url === "/api/thermal-camera/snapshot") {
        return reply(200, { status: "ok", id: "20261215T120002Z-ab12", max_c: 91.2, alerts: READING.alerts });
      }
      return reply(404, { error: "not_found" });
    },
  });
  return { nodes, tab, document, requests, timers };
}

const configured = { ok: true, status: 200, json: async () => ({ configured: true, source: "uvc", verified: false,
  server: "x9-lab", fps: 2, width: 256, height: 192, regions: READING.regions }) };

test("the tab appears when the camera is on, draws the regions and saves a snapshot for an operator", async () => {
  const { nodes, tab, document, requests, timers } = start({ statusReply: configured });
  await document.ready();
  await settle();
  assert.equal(tab.hidden, false);
  assert.equal(nodes["thermal-camera-note"].hidden, false, "an unverified backend is called out");
  assert.equal(nodes["thermal-camera-source"].textContent, "Camera: uvc watching x9-lab");
  assert.equal(nodes["thermal-camera-stage"].style.aspectRatio, "256 / 192");
  assert.equal(nodes["thermal-camera-snapshot"].disabled, false);
  assert.ok(!requests.some(([url]) => url === "/api/thermal-camera/reading"), "nothing is polled until the tab opens");

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await settle();
  await settle();
  const boxes = nodes["thermal-camera-boxes"].children;
  assert.equal(boxes.length, 2);
  assert.equal(boxes[0].dataset.tone, "fault");
  assert.equal(boxes[0].style.left, "60.00%");
  assert.equal(boxes[0].style.width, "25.00%");
  assert.equal(text(boxes[0]), "cpu1 91.2 °C");
  assert.equal(boxes[1].dataset.tone, "ok");
  assert.equal(nodes["thermal-camera-scale-min"].textContent, "26.9 °C");
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "91.2 °C");
  assert.equal(nodes["thermal-camera-hottest"].hidden, false);
  assert.equal(nodes["thermal-camera-hottest"].style.left, "70.00%");
  assert.match(nodes["thermal-camera-image"].src, /^\/api\/thermal-camera\/frame\.png\?t=\d+$/);
  assert.match(nodes["thermal-camera-summary"].textContent, /1 region over threshold: cpu1/);
  assert.match(text(nodes["thermal-camera-regions"]), /cpu1 \| critical \| max 91\.2 °C/);
  assert.equal(nodes["thermal-camera-regions"].children[0].dataset.tone, "fault");
  assert.equal(nodes["thermal-camera-snapshots"].children[0].children[0].href,
    "/api/thermal-camera/snapshots/20261215T120002Z-ab12.png");
  assert.deepEqual(timers, [1000], "polls at the camera's rate, at most once a second");

  await nodes["thermal-camera-snapshot"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/thermal-camera/snapshot" && method === "POST" && body === "{}"));
  assert.match(nodes["thermal-camera-snapshot-status"].textContent, /Saved snapshot 20261215T120002Z-ab12 \(hottest 91\.2 °C\)/);
});

test("the tab stays hidden and nothing more is asked when the camera is off", async () => {
  const off = { ok: false, status: 503, json: async () => ({ error: "thermal_camera_unavailable" }) };
  const { tab, document, requests } = start({ statusReply: off });
  await document.ready();
  await settle();
  assert.equal(tab.hidden, true);
  assert.deepEqual(requests.map(([url]) => url), ["/api/thermal-camera/status"]);
  const notConfigured = { ok: true, status: 200, json: async () => ({ configured: false }) };
  const second = start({ statusReply: notConfigured });
  await second.document.ready();
  await settle();
  assert.equal(second.tab.hidden, true);
});

test("a viewer sees the preview but cannot save a snapshot", async () => {
  const { nodes, document, requests } = start({ statusReply: configured, role: "viewer" });
  await document.ready();
  await settle();
  assert.equal(nodes["thermal-camera-snapshot"].disabled, true);
  assert.match(nodes["thermal-camera-snapshot-status"].textContent, /operator or admin/);
  await nodes["thermal-camera-snapshot"].listeners.click();
  assert.ok(!requests.some(([url]) => url === "/api/thermal-camera/snapshot"));
});

function assertMeasurementsCleared(nodes) {
  assert.equal(nodes["thermal-camera-meta"].textContent, "Waiting for a frame");
  assert.equal(nodes["thermal-camera-scale-min"].textContent, "–");
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "–");
  assert.equal(nodes["thermal-camera-boxes"].children.length, 0);
  assert.equal(nodes["thermal-camera-hottest"].hidden, true);
  assert.equal(nodes["thermal-camera-regions"].children.length, 0);
}

test("a poll finishing after the operator leaves the tab is dropped", async () => {
  const pending = deferred();
  const { nodes, document, requests } = start({ statusReply: configured,
    fetchImpl: (url) => url === "/api/thermal-camera/reading" ? pending.promise : undefined });
  await document.ready();
  await flush();

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  assert.ok(requests.some(([url]) => url === "/api/thermal-camera/reading"));
  document.dispatchEvent({ type: "console:tab", detail: "servers" });
  pending.resolve(reply(200, READING));
  await flush();

  assert.equal(nodes["thermal-camera-summary"].textContent, "");
  assert.equal(nodes["thermal-camera-image"].src, undefined);
  assert.equal(nodes["thermal-camera-boxes"].children.length, 0);
});

test("an older overlapping reading cannot overwrite a newer one", async () => {
  const first = deferred();
  const newer = { ...READING, max_c: 80.1, scale: { min_c: 20, max_c: 80.1 },
    hottest: { ...READING.hottest, c: 80.1 }, regions: [], alerts: [] };
  let readingCalls = 0;
  const { nodes, document } = start({ statusReply: configured, fetchImpl: (url) => {
    if (url !== "/api/thermal-camera/reading") return undefined;
    readingCalls += 1;
    return readingCalls === 1 ? first.promise : reply(200, newer);
  } });
  await document.ready();
  await flush();

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  assert.equal(readingCalls, 2);
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "80.1 °C");

  first.resolve(reply(200, READING));
  await flush();
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "80.1 °C");
  assert.equal(nodes["thermal-camera-boxes"].children.length, 0);
});

test("a slow snapshot list cannot overwrite the list refreshed after saving", async () => {
  const initialList = deferred();
  const oldItem = { id: "old-list-item", saved_at: "2026-12-15T11:59:00Z", max_c: 70, alerts: [] };
  const newItem = { id: "new-list-item", saved_at: "2026-12-15T12:00:03Z", max_c: 80.1, alerts: [] };
  let listCalls = 0;
  const { nodes, document } = start({ statusReply: configured, fetchImpl: (url) => {
    if (url === "/api/thermal-camera/snapshots") {
      listCalls += 1;
      return listCalls === 1 ? initialList.promise : reply(200, { snapshots: [newItem] });
    }
    if (url === "/api/thermal-camera/snapshot") return reply(200, { status: "ok", id: newItem.id, max_c: newItem.max_c, alerts: [] });
    return undefined;
  } });
  await document.ready();
  await flush();

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  assert.equal(listCalls, 1);
  await nodes["thermal-camera-snapshot"].listeners.click();
  assert.equal(nodes["thermal-camera-snapshots"].children[0].children[0].href,
    "/api/thermal-camera/snapshots/new-list-item.png");

  initialList.resolve(reply(200, { snapshots: [oldItem] }));
  await flush();
  assert.equal(nodes["thermal-camera-snapshots"].children[0].children[0].href,
    "/api/thermal-camera/snapshots/new-list-item.png");
});

test("a network failure clears measurements from the previous frame", async () => {
  let readingCalls = 0;
  const { nodes, document } = start({ statusReply: configured, fetchImpl: (url) => {
    if (url !== "/api/thermal-camera/reading") return undefined;
    readingCalls += 1;
    if (readingCalls > 1) throw new Error("hub lost camera");
    return undefined;
  } });
  await document.ready();
  await flush();

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "91.2 °C");
  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();

  assert.match(nodes["thermal-camera-summary"].textContent, /Thermal camera unavailable: hub lost camera/);
  assertMeasurementsCleared(nodes);
});

test("an unsuccessful reading response clears measurements from the previous frame", async () => {
  let readingCalls = 0;
  const { nodes, document } = start({ statusReply: configured, fetchImpl: (url) => {
    if (url !== "/api/thermal-camera/reading") return undefined;
    readingCalls += 1;
    return readingCalls > 1 ? reply(500, { error: "camera_read_failed" }) : undefined;
  } });
  await document.ready();
  await flush();

  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();
  assert.equal(nodes["thermal-camera-scale-max"].textContent, "91.2 °C");
  document.dispatchEvent({ type: "console:tab", detail: "thermal-camera" });
  await flush();

  assert.equal(nodes["thermal-camera-summary"].textContent, "No frame from the camera yet.");
  assertMeasurementsCleared(nodes);
});
