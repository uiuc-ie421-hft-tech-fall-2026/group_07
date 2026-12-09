// The script of web/bmc-console.html with a stand-in for noVNC's RFB: no browser, no network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "../../web/bmc-console.html"), "utf8");
const script = html.match(/<script type="module">([\s\S]*?)<\/script>/)[1]
  .replace(/^\s*import RFB from [^\n]*\n/m, "");

// Runs the page's script. viewers holds every RFB it made, in order; timers the
// setTimeout calls still pending, by id.
function loadPage() {
  const viewers = [];
  const timers = new Map();
  let timerId = 0;
  const documentListeners = new Map();
  class FakeRFB {
    constructor(target, url, options) {
      this.url = url;
      this.options = options;
      this.listeners = new Map();
      this.disconnected = false;
      viewers.push(this);
    }
    addEventListener(type, callback) {
      this.listeners.set(type, [...(this.listeners.get(type) || []), callback]);
    }
    fire(type, detail = {}) {
      for (const callback of this.listeners.get(type) || []) callback({ type, detail });
    }
    disconnect() { this.disconnected = true; }
  }
  const document = {
    hidden: false,
    getElementById: (id) => ({ id, textContent: "" }),
    addEventListener(type, callback) {
      documentListeners.set(type, [...(documentListeners.get(type) || []), callback]);
    },
  };
  vm.runInNewContext(`"use strict";\n${script}`, {
    RFB: FakeRFB,
    document,
    location: { protocol: "https:", host: "kvm.lab" },
    setTimeout: (callback, delay) => { timers.set(++timerId, { callback, delay }); return timerId; },
    clearTimeout: (id) => timers.delete(id),
  }, { filename: "web/bmc-console.html" });
  return {
    viewers,
    delays: () => [...timers.values()].map((timer) => timer.delay),
    runTimer() {
      const [id, timer] = [...timers.entries()][0];
      timers.delete(id);
      timer.callback();
    },
    setHidden(hidden) {
      document.hidden = hidden;
      for (const callback of documentListeners.get("visibilitychange") || []) callback({ type: "visibilitychange" });
    },
  };
}

test("only a page's first connection asks to take the BMC over; a retry does not", () => {
  const page = loadPage();
  assert.equal(page.viewers[0].url, "wss://kvm.lab/bmc-vnc?takeover=1");
  page.viewers[0].fire("disconnect", { code: 1006, clean: false });
  assert.deepEqual(page.delays(), [2000]);
  page.runTimer();
  assert.equal(page.viewers.length, 2);
  assert.equal(page.viewers[1].url, "wss://kvm.lab/bmc-vnc");
});

for (const [code, meaning] of [[4009, "taken over by another viewer"], [4010, "turned away while another viewer holds the BMC"]]) {
  test(`a viewer ${meaning} (${code}) does not reconnect`, () => {
    const page = loadPage();
    page.viewers[0].fire("disconnect", { code, clean: true });
    assert.deepEqual(page.delays(), []);
    assert.equal(page.viewers.length, 1);
  });
}

test("every viewer shows noVNC's dot cursor, since rfb.js draws no cursor for ATEN", () => {
  const page = loadPage();
  page.viewers[0].fire("disconnect", { code: 1006, clean: false });
  page.runTimer();
  assert.deepEqual(page.viewers.map((viewer) => viewer.showDotCursor), [true, true]);
});

test("a tab shown again asks without taking over, and stays stopped when turned away", () => {
  const page = loadPage();
  page.viewers[0].fire("disconnect", { code: 4009, clean: true });
  page.setHidden(true);
  page.setHidden(false);
  assert.equal(page.viewers.length, 2);
  assert.equal(page.viewers[1].url, "wss://kvm.lab/bmc-vnc");
  page.viewers[1].fire("disconnect", { code: 4010, clean: true });
  assert.deepEqual(page.delays(), []);
  assert.equal(page.viewers.length, 2);
});
