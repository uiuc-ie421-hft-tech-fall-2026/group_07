// web/poll.js: the shared poller (hidden-tab pause, panel gating, performance mode, back-off) and
// the shared load-time fetch; and the console's Overview list rendering from the status poll.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { createPoll, PERF_FACTOR, MAX_BACKOFF } = require("../web/poll.js");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

// A virtual clock: timers fire only when the test advances time.
function harness({ perf = false, sections = [], respond } = {}) {
  let clock = 1000;
  let nextId = 1;
  const timers = new Map();
  const docListeners = {};
  const winListeners = {};
  const doc = {
    hidden: false,
    querySelectorAll: (selector) => sections.filter((section) => selector.includes(`"${section.tab}"`)),
    addEventListener(name, handler) { (docListeners[name] ||= []).push(handler); },
    removeEventListener(name, handler) { docListeners[name] = (docListeners[name] || []).filter((h) => h !== handler); },
  };
  const prefs = { perfMode: perf };
  const win = {
    uiPrefs: { get: (key) => prefs[key] },
    addEventListener(name, handler) { (winListeners[name] ||= []).push(handler); },
    removeEventListener(name, handler) { winListeners[name] = (winListeners[name] || []).filter((h) => h !== handler); },
  };
  const requests = [];
  const poll = createPoll({
    document: doc, window: win, now: () => clock,
    setTimeout: (fn, ms) => { const id = nextId++; timers.set(id, { fn, at: clock + ms }); return id; },
    clearTimeout: (id) => timers.delete(id),
    fetch: async (url) => {
      requests.push(url);
      const [status, body] = respond ? respond(url) : [200, { url }];
      return { ok: status === 200, status, json: async () => body };
    },
  });
  async function advance(ms) {
    const end = clock + ms;
    for (;;) {
      const due = [...timers.entries()].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at)[0];
      if (!due) break;
      timers.delete(due[0]);
      clock = Math.max(clock, due[1].at);
      await due[1].fn();
      await settle();
    }
    clock = end;
  }
  const fire = (name) => (docListeners[name] || []).forEach((handler) => handler());
  const firePrefs = () => (winListeners["kvm-ui-prefs"] || []).forEach((handler) => handler({ detail: ["perfMode"] }));
  return { poll, doc, prefs, timers, requests, advance, fire, firePrefs, now: () => clock };
}

test("every() runs on its interval and sets no timer while the tab is hidden", async () => {
  const h = harness();
  let runs = 0;
  h.poll.every(3000, () => { runs += 1; });
  await h.advance(9000);
  assert.equal(runs, 3);

  h.doc.hidden = true;
  await h.advance(3000);           // the due tick finds the tab hidden and does not reschedule
  assert.equal(h.timers.size, 0, "a hidden tab keeps no timer");
  await h.advance(60000);
  assert.equal(runs, 3);

  h.doc.hidden = false;
  h.fire("visibilitychange");      // overdue: runs at once
  await h.advance(0);
  assert.equal(runs, 4);
  await h.advance(3000);
  assert.equal(runs, 5);
});

test("runNow() runs at once though not due, and a wake event after it does not put it off", async () => {
  const h = harness();
  let runs = 0;
  const loop = h.poll.every(60000, () => { runs += 1; }, { immediate: true });
  await h.advance(0);
  assert.equal(runs, 1);
  await h.advance(10000);
  loop.runNow();
  h.fire("visibilitychange");      // a kick re-times to the due time; runNow's stays
  await h.advance(0);
  assert.equal(runs, 2);
  await h.advance(59999);
  assert.equal(runs, 2, "the next run waits a whole interval");
  await h.advance(1);
  assert.equal(runs, 3);
  h.doc.hidden = true;
  loop.runNow();
  await h.advance(0);
  assert.equal(runs, 3, "a hidden tab does not run");
});

test("a panel-gated loop waits for its tab and its wake event", async () => {
  const section = { tab: "monitoring", hidden: true, closest: () => null };
  const h = harness({ sections: [section] });
  let runs = 0;
  h.poll.every(5000, () => { runs += 1; }, { when: () => h.poll.panelShown("monitoring"), wakeOn: ["console:tab"] });
  await h.advance(30000);
  assert.equal(runs, 0);
  assert.equal(h.timers.size, 0);

  section.hidden = false;
  h.fire("console:tab");
  await h.advance(0);
  assert.equal(runs, 1);
  await h.advance(5000);
  assert.equal(runs, 2);

  // Shown in its tab but inside a hidden view (the console while the rack is on screen).
  section.closest = () => ({});
  assert.equal(h.poll.panelShown("monitoring"), false);
  assert.equal(h.poll.panelShown("no-such-tab"), true);
});

test("performance mode stretches intervals and takes effect without a reload", async () => {
  const h = harness({ perf: true });
  assert.equal(h.poll.delay(15000), 15000 * PERF_FACTOR);
  let runs = 0;
  h.poll.every(3000, () => { runs += 1; });
  await h.advance(3000 * PERF_FACTOR - 1);
  assert.equal(runs, 0);
  await h.advance(1);
  assert.equal(runs, 1);

  h.prefs.perfMode = false;
  h.firePrefs();                   // re-times the pending wait to the normal interval
  await h.advance(3000);
  assert.equal(runs, 2);
  assert.equal(h.poll.delay(3000), 3000);

  // Without ui_prefs.js (or with a broken one) it is off.
  const bare = createPoll({ document: h.doc, window: {}, setTimeout() {}, clearTimeout() {}, now: () => 0 });
  assert.equal(bare.perfMode(), false);
  const broken = createPoll({ document: h.doc, window: { uiPrefs: { get() { throw new Error("x"); } } },
    setTimeout() {}, clearTimeout() {}, now: () => 0 });
  assert.equal(broken.delay(1000), 1000);
});

test("failed runs back off, up to a limit, and recover at the normal interval", async () => {
  const h = harness();
  const at = [];
  let ok = false;
  h.poll.every(1000, () => { at.push(h.now()); return ok; });
  await h.advance(1000 + 2000 + 4000 + 4000);
  const gaps = at.slice(1).map((value, i) => value - at[i]);
  assert.deepEqual(gaps, [2000, 4000, 1000 * MAX_BACKOFF]);
  ok = true;
  await h.advance(4000);           // this run succeeds
  const before = at.length;
  await h.advance(1000);
  assert.equal(at.length, before + 1);
});

test("stop() removes the timer and listeners", async () => {
  const h = harness();
  let runs = 0;
  const loop = h.poll.every(1000, () => { runs += 1; });
  loop.stop();
  assert.equal(h.timers.size, 0);
  h.fire("visibilitychange");
  await h.advance(5000);
  assert.equal(runs, 0);
});

test("getJson shares one request between callers and expires after its ttl", async () => {
  const h = harness();
  const [a, b] = await Promise.all([h.poll.getJson("/api/auth/me"), h.poll.getJson("/api/auth/me")]);
  assert.equal(a, b);
  assert.deepEqual(h.requests, ["/api/auth/me"]);
  await h.advance(2000);
  await h.poll.getJson("/api/auth/me");
  assert.equal(h.requests.length, 1, "reused within the ttl");
  await h.advance(1);
  await h.poll.getJson("/api/auth/me");
  assert.equal(h.requests.length, 2, "asked again once it expired");
});

test("getJson does not keep a failure", async () => {
  let status = 401;
  const h = harness({ respond: () => [status, {}] });
  await assert.rejects(h.poll.getJson("/api/capabilities"), (error) => error.status === 401);
  status = 200;
  assert.deepEqual(await h.poll.getJson("/api/capabilities"), {});
  assert.equal(h.requests.length, 2);
});

test("in the console, the Overview server list renders from the status poll instead of polling", async () => {
  const ids = ["fleet-section", "fleet-list", "fleet-meta", "fleet-headline", "fleet-stale"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["fleet-stale"].hidden = true;
  const document = documentDouble(nodes, { body: { dataset: {} } });
  const requests = [];
  const timers = [];
  const context = {
    document, consoleFleetBmc() {},
    setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; }, clearTimeout() {},
    fetch: async (url) => { requests.push(url); return { ok: true, status: 200, json: async () => ({}) }; },
  };
  context.window = context;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/servers.js"), "utf8"), context);
  await document.ready();
  await settle();
  assert.deepEqual(requests, []);
  assert.equal(timers.length, 0);

  const fleet = { total: 1, counts: { ok: 1 }, servers: [{ name: "x9", state: "ok", power: "on" }] };
  const publish = (detail) => document.dispatchEvent(new CustomEventDouble("console:status", { detail }));
  publish({ fleet: null, failed: {} });            // not loaded yet: not stale
  assert.equal(nodes["fleet-stale"].hidden, true);
  publish({ fleet, failed: {} });
  assert.match(text(nodes["fleet-list"]), /x9/);
  publish({ fleet: null, failed: { fleet: true } }); // the hub stopped answering
  assert.equal(nodes["fleet-stale"].hidden, false);
  assert.match(text(nodes["fleet-list"]), /x9/, "the last list stays");
  publish({ fleet: { ...fleet }, failed: {} });
  assert.equal(nodes["fleet-stale"].hidden, true);
  assert.deepEqual(requests, []);
});
