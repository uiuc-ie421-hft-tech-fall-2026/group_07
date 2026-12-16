const test = require("node:test");
const assert = require("node:assert/strict");
const { createUiPrefs, DEFAULTS, STORAGE_KEY, LEGACY_RACK_KEY, EVENT } = require("../web/ui_prefs.js");

function memoryStorage(initial = {}) {
  const data = new Map(Object.entries(initial));
  return { data, getItem: (key) => (data.has(key) ? data.get(key) : null), setItem: (key, value) => data.set(key, String(value)),
    removeItem: (key) => data.delete(key) };
}

test("defaults when nothing is stored, and nothing is written until a change", () => {
  const storage = memoryStorage();
  const prefs = createUiPrefs(storage, new EventTarget());
  assert.deepEqual(prefs.all(), { rackView: "2d", perfMode: false, landing: "rack", showUnplaced: true });
  assert.deepEqual(prefs.all(), { ...DEFAULTS });
  assert.equal(storage.data.size, 0);
  assert.equal(prefs.get("perfMode"), false);
});

test("the old rack-view-mode key is moved in once", () => {
  const storage = memoryStorage({ [LEGACY_RACK_KEY]: "3d" });
  const prefs = createUiPrefs(storage, new EventTarget());
  assert.equal(prefs.get("rackView"), "3d");
  assert.equal(storage.getItem(LEGACY_RACK_KEY), null);
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)), { v: 1, prefs: { ...DEFAULTS, rackView: "3d" } });
  // An unknown old value is ignored.
  assert.equal(createUiPrefs(memoryStorage({ [LEGACY_RACK_KEY]: "4d" }), null).get("rackView"), "2d");
  // The new key wins over a stale old one.
  const both = memoryStorage({ [LEGACY_RACK_KEY]: "3d", [STORAGE_KEY]: JSON.stringify({ v: 1, prefs: { rackView: "2d" } }) });
  assert.equal(createUiPrefs(both, null).get("rackView"), "2d");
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
  assert.deepEqual(JSON.parse(storage.getItem(STORAGE_KEY)).prefs, { rackView: "2d", perfMode: true, landing: "console", showUnplaced: false });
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
