const test = require("node:test");
const assert = require("node:assert/strict");
const { createUiPrefs, setupHubSettings, DEFAULTS, STORAGE_KEY, LEGACY_RACK_KEY, EVENT, HUB_SETTINGS_URL } =
  require("../web/ui_prefs.js");

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return { data, getItem: (key) => (data.has(key) ? data.get(key) : null), setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key) };
}

test("defaults when nothing is stored, and nothing is written until a change", () => {
  const storage = memoryStorage();
  const prefs = createUiPrefs(storage, new EventTarget());
  assert.deepEqual(prefs.all(), { rackView: "dashboard", perfMode: false, landing: "rack", showUnplaced: true });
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
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)).prefs, { rackView: "dashboard", perfMode: true, landing: "console", showUnplaced: false });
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
