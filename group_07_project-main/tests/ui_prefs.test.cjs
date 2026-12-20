const test = require("node:test");
const assert = require("node:assert/strict");
const { createUiPrefs, setupHubSettings, DEFAULTS, STORAGE_KEY, LEGACY_RACK_KEY, EVENT,
  TEMP_UNIT_EVENT, normalizeTempUnit, convertTempC, formatTempC,
  HUB_SETTINGS_URL, AGENT_SETTINGS_URL, SCREEN_SETTINGS_EVENT } = require("../web/ui_prefs.js");

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return { data, getItem: (key) => (data.has(key) ? data.get(key) : null), setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key) };
}

test("defaults when nothing is stored, and nothing is written until a change", () => {
  const storage = memoryStorage();
  const prefs = createUiPrefs(storage, new EventTarget());
  assert.deepEqual(prefs.all(), { rackView: "dashboard", perfMode: false, landing: "rack", showUnplaced: true, tempUnit: "C" });
  assert.deepEqual(prefs.all(), { ...DEFAULTS });
  assert.equal(storage.data.size, 0);
  assert.equal(prefs.get("perfMode"), false);
});

test("the old rack-view-mode key is moved in once", () => {
  const storage = memoryStorage({ [LEGACY_RACK_KEY]: "3d" });
  const prefs = createUiPrefs(storage, new EventTarget());
  assert.equal(prefs.get("rackView"), "3d");
  assert.equal(storage.getItem(LEGACY_RACK_KEY), null);
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)), { v: 1, prefs: { ...DEFAULTS, rackView: "3d" }, home: "dashboard" });
  // An unknown old value is ignored; the old 2D (then the default) becomes the dashboard.
  assert.equal(createUiPrefs(memoryStorage({ [LEGACY_RACK_KEY]: "4d" }), null).get("rackView"), "dashboard");
  assert.equal(createUiPrefs(memoryStorage({ [LEGACY_RACK_KEY]: "2d" }), null).get("rackView"), "dashboard");
  // The new key wins over a stale old one.
  const both = memoryStorage({ [LEGACY_RACK_KEY]: "3d", [STORAGE_KEY]: JSON.stringify({ v: 1, prefs: { rackView: "2d" }, home: "dashboard" }) });
  assert.equal(createUiPrefs(both, null).get("rackView"), "2d");
});

test("a 2D view stored before the dashboard existed opens the dashboard once", () => {
  // Stored before the dashboard: 2D was the default, so it moves to the dashboard and is marked.
  const storage = memoryStorage({ [STORAGE_KEY]: JSON.stringify({ v: 1, prefs: { ...DEFAULTS, rackView: "2d", perfMode: true } }) });
  const prefs = createUiPrefs(storage, null);
  assert.deepEqual(prefs.all(), { ...DEFAULTS, perfMode: true });
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)), { v: 1, prefs: { ...DEFAULTS, perfMode: true }, home: "dashboard" });
  // Chosen again afterwards, 2D stays; 3D was always a choice.
  assert.equal(prefs.set("rackView", "2d"), true);
  assert.equal(createUiPrefs(storage, null).get("rackView"), "2d");
  const old3d = memoryStorage({ [STORAGE_KEY]: JSON.stringify({ v: 1, prefs: { rackView: "3d" } }) });
  assert.equal(createUiPrefs(old3d, null).get("rackView"), "3d");
  // Another tab's write is read without being written back.
  const target = new EventTarget();
  const tabs = memoryStorage();
  const live = createUiPrefs(tabs, target);
  const before = JSON.stringify({ v: 1, prefs: { ...DEFAULTS, rackView: "2d" } });
  tabs.setItem(STORAGE_KEY, before);
  live.reload();
  assert.equal(live.get("rackView"), "dashboard");
  assert.equal(tabs.getItem(STORAGE_KEY), before);
});

test("corrupt, foreign or invalid stored values fall back to the defaults", () => {
  assert.deepEqual(createUiPrefs(memoryStorage({ [STORAGE_KEY]: "{not json" }), null).all(), { ...DEFAULTS });
  assert.deepEqual(createUiPrefs(memoryStorage({ [STORAGE_KEY]: JSON.stringify({ v: 99, prefs: { perfMode: true } }) }), null).all(), { ...DEFAULTS });
  const mixed = createUiPrefs(memoryStorage({ [STORAGE_KEY]: JSON.stringify({ v: 1, prefs: { perfMode: "yes", landing: "servers", rackView: "4d", extra: 1 } }) }), null);
  assert.deepEqual(mixed.all(), { ...DEFAULTS, landing: "servers" });
  const throwing = { getItem() { throw new Error("denied"); }, setItem() { throw new Error("denied"); }, removeItem() {} };
  const prefs = createUiPrefs(throwing, null);
  assert.equal(prefs.set("perfMode", true), true);  // still applies to this page
  assert.equal(prefs.get("perfMode"), true);
});

test("changes are validated, saved and announced", () => {
  const storage = memoryStorage();
  const target = new EventTarget();
  const events = [];
  target.addEventListener(EVENT, (event) => events.push(event.detail));
  const prefs = createUiPrefs(storage, target, () => ({ matches: false }));
  assert.equal(prefs.set("rackView", "4d"), false);
  assert.equal(prefs.set("nope", true), false);
  assert.equal(prefs.set("perfMode", "true"), false);
  assert.equal(events.length, 0);
  assert.equal(prefs.reducedMotion(), false);
  assert.equal(prefs.set("perfMode", true), true);
  assert.equal(prefs.set("perfMode", true), false);   // no change, no event
  assert.equal(prefs.reducedMotion(), true);
  assert.deepEqual(events.map((e) => e.changed), [["perfMode"]]);
  assert.equal(events[0].prefs.perfMode, true);
  assert.deepEqual(prefs.update({ landing: "console", showUnplaced: false, rackView: "bad" }), ["landing", "showUnplaced"]);
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)).prefs, { rackView: "dashboard", perfMode: true, landing: "console", showUnplaced: false, tempUnit: "C" });
  assert.deepEqual(prefs.reset(), ["perfMode", "landing", "showUnplaced"]);
  assert.deepEqual(prefs.all(), { ...DEFAULTS });
  assert.equal(createUiPrefs(memoryStorage(), null, () => ({ matches: true })).reducedMotion(), true);
});

test("a change made in another tab is picked up without writing it back", () => {
  const storage = memoryStorage();
  const target = new EventTarget();
  const events = [];
  target.addEventListener(EVENT, (event) => events.push(event.detail.changed));
  const prefs = createUiPrefs(storage, target);
  storage.setItem(STORAGE_KEY, JSON.stringify({ v: 1, prefs: { ...DEFAULTS, rackView: "3d" } }));
  assert.deepEqual(prefs.reload(), ["rackView"]);
  assert.equal(prefs.get("rackView"), "3d");
  assert.deepEqual(events, [["rackView"]]);
});

// The Settings panel's Hub section, with a stand-in fieldset and a fake hub.
function hubSection(answers) {
  const box = { checked: false, disabled: true, listeners: {}, addEventListener(type, callback) { this.listeners[type] = callback; } };
  const status = { textContent: "" };
  const section = { querySelector: (selector) => ({ '[name="hub-view_only_wake"]': box, "[data-hub-status]": status })[selector] };
  const requests = [];
  const fetch = async (url, options) => {
    requests.push({ url, method: options.method || "GET", body: options.body });
    const [status_, data] = answers.shift();
    return { ok: status_ < 400, status: status_, json: async () => data };
  };
  return { box, status, requests, hub: setupHubSettings(section, fetch) };
}

test("the Hub section shows the hub's setting, off and read-only unless an admin", async () => {
  const viewer = hubSection([[200, { view_only_wake: false, can_change: false }]]);
  await viewer.hub.refresh();
  assert.deepEqual(viewer.requests, [{ url: HUB_SETTINGS_URL, method: "GET", body: undefined }]);
  assert.deepEqual([viewer.box.checked, viewer.box.disabled], [false, true]);
  assert.equal(viewer.status.textContent, "Only an admin can change this.");
  // A change event from a disabled box (or a forged one) sends nothing.
  viewer.box.checked = true;
  await viewer.box.listeners.change();
  assert.equal(viewer.requests.length, 1);

  const admin = hubSection([[200, { view_only_wake: false, can_change: true }]]);
  await admin.hub.refresh();
  assert.deepEqual([admin.box.checked, admin.box.disabled, admin.status.textContent], [false, false, ""]);
});

test("an admin's change is saved on the hub, and a refused one is undone", async () => {
  const admin = hubSection([[200, { view_only_wake: false, can_change: true }],
    [200, { view_only_wake: true, can_change: true }],
    [403, { error: "admin role required" }]]);
  await admin.hub.refresh();
  admin.box.checked = true;
  await admin.box.listeners.change();
  assert.deepEqual(admin.requests[1], { url: HUB_SETTINGS_URL, method: "PUT", body: JSON.stringify({ view_only_wake: true }) });
  assert.deepEqual([admin.box.checked, admin.box.disabled, admin.status.textContent], [true, false, "Saved on the hub."]);
  admin.box.checked = false;
  await admin.box.listeners.change();
  assert.equal(admin.box.checked, true, "the hub kept it on");
  assert.equal(admin.status.textContent, "Not saved: admin role required");
});

test("a hub that does not answer leaves the box disabled and says so", async () => {
  const section = hubSection([[502, null]]);
  await section.hub.refresh();
  assert.equal(section.box.disabled, true);
  assert.equal(section.status.textContent, "Could not read the hub's settings: HTTP 502");
});

function fullHubSection(routes) {
  const control = () => ({ checked: false, value: "", disabled: true, hidden: false, listeners: {},
    addEventListener(type, callback) { this.listeners[type] = callback; } });
  const box = control();
  const status = { textContent: "" };
  const maxHour = control();
  const minInterval = control();
  const saveBtn = control();
  saveBtn.hidden = true;
  const screenStatus = { textContent: "" };
  const map = {
    '[name="hub-view_only_wake"]': box,
    "[data-hub-status]": status,
    '[name="hub-screen_max_per_hour"]': maxHour,
    '[name="hub-screen_min_interval_s"]': minInterval,
    "[data-hub-screen-save]": saveBtn,
    "[data-hub-screen-status]": screenStatus,
  };
  const section = { querySelector: (selector) => map[selector] };
  const requests = [];
  const events = [];
  const target = new EventTarget();
  target.addEventListener(SCREEN_SETTINGS_EVENT, (event) => events.push(event.detail));
  const fetch = async (url, options = {}) => {
    const method = options.method || "GET";
    requests.push({ url, method, body: options.body });
    const [status_, data] = routes.shift();
    return { ok: status_ < 400, status: status_, json: async () => data };
  };
  return { box, status, maxHour, minInterval, saveBtn, screenStatus, requests, events,
    hub: setupHubSettings(section, fetch, target) };
}

test("screen rate limits in Settings are read-only for viewers and operators", async () => {
  for (const role of ["viewer", "operator"]) {
    const panel = fullHubSection([
      [200, { view_only_wake: false, can_change: false }],
      [200, { role, config: { SCREEN_MAX_PER_HOUR: "18", SCREEN_MIN_INTERVAL_S: "10", REVISION: "r1" } }],
    ]);
    await panel.hub.refresh();
    assert.deepEqual([panel.maxHour.value, panel.minInterval.value], ["18", "10"]);
    assert.deepEqual([panel.maxHour.disabled, panel.minInterval.disabled, panel.saveBtn.hidden, panel.saveBtn.disabled],
      [true, true, true, true]);
    assert.equal(panel.screenStatus.textContent, "Only an admin can change screen limits.");
    panel.maxHour.value = "5";
    await panel.saveBtn.listeners.click();
    assert.equal(panel.requests.length, 2);
  }
});

test("an admin validates, saves, reloads on 409, and restores on failure for screen rate limits", async () => {
  const panel = fullHubSection([
    [200, { view_only_wake: false, can_change: true }],
    [200, { role: "admin", config: { SCREEN_MAX_PER_HOUR: "30", SCREEN_MIN_INTERVAL_S: "20", REVISION: "r1" } }],
    [200, { config: { SCREEN_MAX_PER_HOUR: "12", SCREEN_MIN_INTERVAL_S: "5", REVISION: "r2" } }],
    [409, { error: "settings changed elsewhere" }],
    [200, { role: "admin", config: { SCREEN_MAX_PER_HOUR: "45", SCREEN_MIN_INTERVAL_S: "15", REVISION: "r3" } }],
    [400, { error: "SCREEN_MAX_PER_HOUR must be a whole number from 0 to 600" }],
  ]);
  await panel.hub.refresh();
  assert.deepEqual([panel.maxHour.disabled, panel.minInterval.disabled, panel.saveBtn.hidden, panel.saveBtn.disabled],
    [false, false, false, false]);

  for (const [badHour, badInterval] of [["-1", "20"], ["601", "20"], ["1.5", "20"], ["", "20"], ["10", "3601"], ["10", "x"]]) {
    panel.maxHour.value = badHour;
    panel.minInterval.value = badInterval;
    await panel.saveBtn.listeners.click();
    assert.match(panel.screenStatus.textContent, /Enter whole numbers/);
  }
  assert.equal(panel.requests.length, 2);

  panel.maxHour.value = "012";
  panel.minInterval.value = "5";
  await panel.saveBtn.listeners.click();
  assert.deepEqual(panel.requests[2], {
    url: AGENT_SETTINGS_URL,
    method: "PUT",
    body: JSON.stringify({ SCREEN_MAX_PER_HOUR: "12", SCREEN_MIN_INTERVAL_S: "5", REVISION: "r1" }),
  });
  assert.deepEqual([panel.maxHour.value, panel.minInterval.value, panel.screenStatus.textContent],
    ["12", "5", "Screen limits saved."]);
  assert.deepEqual(panel.events, [{ max_per_hour: 12, min_interval_s: 5 }]);

  panel.maxHour.value = "20";
  await panel.saveBtn.listeners.click();
  assert.equal(panel.requests[4].url, AGENT_SETTINGS_URL);
  assert.equal(panel.requests[4].method, "GET");
  assert.deepEqual([panel.maxHour.value, panel.minInterval.value], ["45", "15"]);
  assert.match(panel.screenStatus.textContent, /changed elsewhere; reloaded latest values/);

  panel.maxHour.value = "50";
  await panel.saveBtn.listeners.click();
  assert.deepEqual([panel.maxHour.value, panel.minInterval.value], ["45", "15"]);
  assert.equal(panel.screenStatus.textContent, "Not saved: SCREEN_MAX_PER_HOUR must be a whole number from 0 to 600");
});

test("temperature unit defaults to C, converts cleanly, validates choices, and emits kvm-temp-unit", () => {
  assert.equal(normalizeTempUnit(undefined), "C");
  assert.equal(normalizeTempUnit("F"), "F");
  assert.equal(normalizeTempUnit("°f"), "F");
  assert.equal(normalizeTempUnit("K"), "C");
  assert.equal(convertTempC(47, "C"), 47);
  assert.ok(Math.abs(convertTempC(47, "F") - 116.6) < 1e-9);
  assert.equal(convertTempC(NaN, "F"), null);
  assert.equal(formatTempC(47, "C"), "47 °C");
  assert.equal(formatTempC(47, "F"), "116.6 °F");
  assert.equal(formatTempC(0, "F"), "32 °F");
  assert.equal(formatTempC(47.2, "C"), "47.2 °C");
  assert.equal(formatTempC(true, "F"), "");

  const storage = memoryStorage();
  const target = new EventTarget();
  const unitEvents = [];
  target.addEventListener(TEMP_UNIT_EVENT, (event) => unitEvents.push(event.detail));
  const prefs = createUiPrefs(storage, target);
  assert.equal(prefs.get("tempUnit"), "C");
  assert.equal(prefs.formatTempC(47), "47 °C");
  assert.equal(prefs.set("tempUnit", "K"), false);
  assert.equal(unitEvents.length, 0);

  assert.equal(prefs.set("tempUnit", "F"), true);
  assert.equal(prefs.formatTempC(47), "116.6 °F");
  assert.deepEqual(unitEvents, [{ unit: "F" }]);
  assert.equal(JSON.parse(storage.getItem(STORAGE_KEY)).prefs.tempUnit, "F");

  assert.equal(prefs.set("tempUnit", "F"), false);
  assert.equal(unitEvents.length, 1);

  assert.deepEqual(prefs.reset(), ["tempUnit"]);
  assert.equal(prefs.get("tempUnit"), "C");
  assert.deepEqual(unitEvents, [{ unit: "F" }, { unit: "C" }]);

  // Another tab's change fires kvm-temp-unit without rewriting storage.
  storage.setItem(STORAGE_KEY, JSON.stringify({ v: 1, prefs: { ...DEFAULTS, tempUnit: "F" }, home: "dashboard" }));
  assert.deepEqual(prefs.reload(), ["tempUnit"]);
  assert.deepEqual(unitEvents, [{ unit: "F" }, { unit: "C" }, { unit: "F" }]);
});
