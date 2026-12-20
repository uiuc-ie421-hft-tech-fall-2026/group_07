// The script of web/bmc-console.html with a stand-in for noVNC's RFB: no browser, no network.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "../../web/bmc-console.html"), "utf8");
const script = html.match(/<script type="module">([\s\S]*?)<\/script>/)[1]
  .replace(/^\s*import RFB from [^\n]*\n/m, "");

const PROGRESS = ["connecting", "connected", "partial"];

// Runs the page's script, in a frame of the dashboard unless framed is false, loaded
// with search as its query and hash as its URL fragment. viewers holds every RFB it made, in order; timers the
// setTimeout calls still pending, by id; posted what it sent the dashboard. listing, when given, is
// what /bmc-video-servers answers (fetched records each URL asked); without it the page has no fetch.
function loadPage({ framed = true, hash = "#1", search = "", listing } = {}) {
  const fetched = [];
  const viewers = [];
  const posted = [];
  const timers = new Map();
  let timerId = 0;
  const documentListeners = new Map();
  class FakeRFB {
    constructor(target, url, options) {
      this.url = url;
      this.options = options;
      this.listeners = new Map();
      this.disconnected = false;
      this.keys = [];
      this.wakes = 0;
      viewers.push(this);
    }
    addEventListener(type, callback) {
      this.listeners.set(type, [...(this.listeners.get(type) || []), callback]);
    }
    fire(type, detail = {}) {
      for (const callback of this.listeners.get(type) || []) callback({ type, detail });
    }
    disconnect() { this.disconnected = true; }
    sendKey(keysym, code) { this.keys.push([keysym, code]); }
    sendWakeKey() { this.wakes += 1; }
    focus() {}
  }
  // One element per id, so the page and the test see the same Wake button.
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) {
      const listeners = new Map();
      elements.set(id, {
        id, textContent: "", hidden: id === "wake" || id === "wake-note" || id === "waiting",
        addEventListener(type, callback) { listeners.set(type, [...(listeners.get(type) || []), callback]); },
        click() { for (const callback of listeners.get("click") || []) callback({ type: "click" }); },
      });
    }
    return elements.get(id);
  };
  const document = {
    hidden: false,
    getElementById: element,
    addEventListener(type, callback) {
      documentListeners.set(type, [...(documentListeners.get(type) || []), callback]);
    },
  };
  const window = {};
  // postMessage hands over a copy, as a browser does.
  window.parent = framed ? { postMessage: (data, targetOrigin) => posted.push({ data: { ...data }, targetOrigin }) }
    : window;
  vm.runInNewContext(`"use strict";\n${script}`, {
    RFB: FakeRFB,
    document,
    window,
    location: { protocol: "https:", host: "kvm.lab", origin: "https://kvm.lab", hash, search },
    URLSearchParams,
    ...(listing === undefined ? {} : {
      fetch: async (url) => {
        fetched.push(url);
        return { ok: true, json: async () => listing };
      },
    }),
    setTimeout: (callback, delay) => { timers.set(++timerId, { callback, delay }); return timerId; },
    clearTimeout: (id) => timers.delete(id),
  }, { filename: "web/bmc-console.html" });
  return {
    viewers,
    posted,
    fetched,
    // What the page told the dashboard, without its progress reports ("connecting", "connected").
    states: () => posted.map((message) => message.data.state).filter((state) => !PROGRESS.includes(state)),
    element,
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

test("the page tells the dashboard each step, and once a viewer draws, with its load number, to its own origin", () => {
  const page = loadPage({ hash: "#7" });
  const message = (state) => ({ data: { type: "bmc-video", state, load: "7" }, targetOrigin: "https://kvm.lab" });
  assert.deepEqual(page.posted, [message("connecting")]);
  page.viewers[0].fire("connect");
  assert.deepEqual(page.posted, [message("connecting"), message("connected")]);
  page.viewers[0].fire("videoframe", { full: false });
  assert.deepEqual(page.posted, [message("connecting"), message("connected"), message("partial"), message("active")]);
  page.viewers[0].fire("videoframe", { full: false });
  assert.equal(page.posted.length, 4);
  page.viewers[0].fire("videoframe", { full: true });
  assert.deepEqual(page.posted, [message("connecting"), message("connected"), message("partial"), message("active")]);
});

test("a BMC that never answers the handshake is given up on, with the reason", () => {
  // noVNC has no limit of its own before "connect": the bridge could hold the page for minutes.
  const page = loadPage({ search: "?server=x9-lab&view_only=1" });
  assert.deepEqual(page.delays(), [45000]);
  page.runTimer();
  assert.equal(page.viewers[0].disconnected, true);
  assert.deepEqual(page.posted.at(-1).data, { type: "bmc-video", state: "failed", load: "1",
    detail: "the BMC did not answer within 45 s" });
  assert.match(page.element("state").textContent, /did not answer within 45 s/);
  // A late event from the abandoned viewer changes nothing; the retry gets its own limit.
  page.viewers[0].fire("disconnect", { code: 1006 });
  assert.deepEqual(page.delays(), [2000]);
  page.runTimer();
  assert.deepEqual(page.delays(), [45000]);
  page.viewers[1].fire("connect");
  assert.deepEqual(page.delays(), [20000]);
});

test("the bridge's close code says which step failed", () => {
  for (const [code, detail] of [[4011, "the BMC's web login failed"], [4012, "the BMC's iKVM port did not answer"],
    [4013, "the BMC's iKVM handshake failed"]]) {
    const page = loadPage();
    page.viewers[0].fire("disconnect", { code, clean: true });
    assert.deepEqual(page.posted.at(-1).data, { type: "bmc-video", state: "failed", load: "1", detail });
    assert.match(page.element("state").textContent, new RegExp(detail));
  }
  const page = loadPage();
  page.viewers[0].fire("connect");
  page.runTimer();
  assert.equal(page.posted.at(-1).data.detail, "no video updates arrived in 20 s after connection");
});

test("a connected viewer that never draws releases the X9 slot", () => {
  const page = loadPage();
  page.viewers[0].fire("connect");
  assert.deepEqual(page.delays(), [20000]);
  page.runTimer();
  assert.equal(page.viewers[0].disconnected, true);
  assert.deepEqual(page.states(), ["no-frame"]);
  assert.match(page.posted.at(-1).data.detail, /no video updates arrived/);
  page.viewers[0].fire("videoframe", { full: true });
  assert.deepEqual(page.states(), ["no-frame"]);
});

test("painted subrect updates activate video without marking a shareable full frame", () => {
  const { page, canvas, viewer } = pageWithCanvas();
  viewer.fire("connect");
  viewer.fire("videoframe", { full: false });
  assert.deepEqual(page.states(), ["active"]);
  assert.match(page.element("state").textContent, /video active/);
  assert.equal(canvas.kvmCompleteFrame, undefined);
  assert.deepEqual(page.delays(), []);
});

test("partial-only buffered reconnects keep the input lock and eventually report their timeout", () => {
  const page = loadPage();
  page.viewers[0].fire("videoframe", { full: true });
  page.viewers[0].fire("disconnect", { code: 1006 });
  for (let attempt = 1; attempt <= 4; attempt++) {
    page.runTimer();
    const next = page.viewers[attempt];
    next.fire("connect");
    next.fire("videoframe", { full: false });
    assert.equal(page.element("waiting").hidden, false);
    assert.equal(next.viewOnly, true);
    assert.deepEqual(page.delays(), [20000]);
    page.runTimer();
    assert.equal(next.disconnected, true);
  }
  assert.equal(page.element("waiting").hidden, true);
  assert.equal(page.states().at(-1), "no-frame");
  assert.match(page.posted.at(-1).data.detail, /only partial video updates/);
});

test("a viewer taken over or turned away tells the dashboard the BMC is busy", () => {
  const page = loadPage();
  page.viewers[0].fire("videoframe", { full: true });
  page.viewers[0].fire("disconnect", { code: 4009, clean: true });
  page.setHidden(true);
  page.setHidden(false);
  page.viewers[1].fire("disconnect", { code: 4010, clean: true });
  assert.deepEqual(page.states(), ["active", "busy", "busy"]);
});

test("a transient disconnect keeps the viewer until a fatal auth failure", () => {
  const page = loadPage();
  page.viewers[0].fire("disconnect", { code: 1006, clean: false });
  assert.deepEqual(page.states(), ["failed"]);
  page.runTimer();
  page.viewers[1].fire("videoframe", { full: true });
  page.viewers[1].fire("disconnect", { code: 1006, clean: false });
  assert.deepEqual(page.states(), ["failed", "active", "buffering"]);
  page.runTimer();
  page.viewers[2].fire("securityfailure", { status: 1 });
  page.viewers[2].fire("disconnect", { code: 1000, clean: true });
  assert.deepEqual(page.states(), ["failed", "active", "buffering", "failed"]);
});

test("a page opened on its own, outside the dashboard, posts nothing", () => {
  const page = loadPage({ framed: false });
  page.viewers[0].fire("videoframe", { full: true });
  page.viewers[0].fire("disconnect", { code: 4009, clean: true });
  assert.deepEqual(page.posted, []);
});

test("a sleeping host display keeps the session and offers a Shift key to wake it", () => {
  const page = loadPage();
  const viewer = page.viewers[0];
  const wake = page.element("wake");
  viewer.fire("connect");
  assert.deepEqual(page.delays(), [20000]);
  viewer.fire("screenoff");
  assert.deepEqual(page.delays(), [], "the no-frame timer stops: the BMC is answering");
  assert.equal(viewer.disconnected, false);
  assert.equal(wake.hidden, false);
  assert.match(page.element("state").textContent, /asleep/);
  assert.deepEqual(page.states(), ["asleep"]);
  wake.click();
  assert.deepEqual(viewer.keys, [[0xffe1, "ShiftLeft"]]);
  viewer.fire("videoframe", { full: true });
  assert.equal(wake.hidden, true);
  assert.deepEqual(page.states(), ["asleep", "active"]);
});

test("the Wake button goes away with its viewer and sends nothing once disconnected", () => {
  const page = loadPage();
  const wake = page.element("wake");
  page.viewers[0].fire("screenoff");
  page.viewers[0].fire("disconnect", { code: 4009, clean: true });
  assert.equal(wake.hidden, true);
  wake.click();
  assert.deepEqual(page.viewers[0].keys, []);
});

test("the page connects to the server web/app.js names, and only its first attempt takes over", () => {
  const page = loadPage({ search: "?server=x10" });
  assert.equal(page.viewers[0].url, "wss://kvm.lab/bmc-vnc?server=x10&takeover=1");
  assert.equal(page.viewers[0].viewOnly, false);
  page.viewers[0].fire("disconnect", { code: 1006, clean: false });
  page.runTimer();
  assert.equal(page.viewers[1].url, "wss://kvm.lab/bmc-vnc?server=x10");
  assert.doesNotMatch(page.element("state").textContent, /view only/);
});

test("a view-only server shows so and sends no input; without the setting it offers no Wake key", () => {
  const page = loadPage({ search: "?server=x9-lab&view_only=1" });
  const viewer = page.viewers[0];
  const wake = page.element("wake");
  assert.equal(viewer.url, "wss://kvm.lab/bmc-vnc?server=x9-lab&takeover=1");
  assert.equal(viewer.viewOnly, true);
  assert.match(page.element("state").textContent, /view only$/);
  viewer.fire("screenoff");
  assert.equal(wake.hidden, true);
  assert.match(page.element("state").textContent, /asleep.* · view only$/);
  wake.click();
  assert.deepEqual(viewer.keys, []);
  viewer.fire("videoframe", { full: true });
  assert.equal(page.element("state").textContent, "BMC video active · view only");
});

// The bridge's /bmc-video-servers with the hub's view-only wake setting off or on.
const listing = (wake) => ({ servers: [{ name: "x10", access: "control", view_only: false, wake: true },
  { name: "x9-lab", access: "read", view_only: true, wake }], default: "x9-lab" });
const settle = () => new Promise((resolve) => setImmediate(resolve));

test("a view-only server offers Wake on a sleeping display when an admin has allowed it", async () => {
  const page = loadPage({ search: "?server=x9-lab&view_only=1", listing: listing(true) });
  const viewer = page.viewers[0];
  const wake = page.element("wake");
  viewer.fire("connect");
  viewer.fire("screenoff");
  assert.equal(wake.hidden, true, "not before the setting is known");
  await settle();
  assert.deepEqual(page.fetched, ["/bmc-video-servers"]);
  assert.equal(wake.hidden, false);
  assert.equal(page.element("wake-note").hidden, true);
  assert.equal(viewer.viewOnly, true, "the rest of the input stays off");
  wake.click();
  // The view-only wake key, not a typed key: rfb.js sends it despite view only.
  assert.equal(viewer.wakes, 1);
  assert.deepEqual(viewer.keys, []);
  assert.match(page.element("state").textContent, /Waking server display.* · view only$/);
  viewer.fire("videoframe", { full: true });
  assert.equal(wake.hidden, true);
  assert.equal(page.element("state").textContent, "BMC video active · view only");
});

test("with waking off, a view-only server says so and offers no Wake", async () => {
  const page = loadPage({ search: "?server=x9-lab&view_only=1", listing: listing(false) });
  const viewer = page.viewers[0];
  viewer.fire("screenoff");
  await settle();
  assert.equal(page.element("wake").hidden, true);
  const note = page.element("wake-note");
  assert.equal(note.hidden, false);
  page.element("wake").click();
  assert.deepEqual([viewer.wakes, viewer.keys], [0, []]);
  viewer.fire("videoframe", { full: true });
  assert.equal(note.hidden, true);
});

test("the bridge's default server's setting counts when the page names none", async () => {
  const page = loadPage({ search: "?view_only=1", listing: listing(true) });
  page.viewers[0].fire("screenoff");
  await settle();
  assert.equal(page.element("wake").hidden, false);
});

test("a picture or a disconnect before the setting arrives shows no Wake", async () => {
  const page = loadPage({ search: "?server=x9-lab&view_only=1", listing: listing(true) });
  page.viewers[0].fire("screenoff");
  page.viewers[0].fire("videoframe", { full: true });
  await settle();
  assert.equal(page.element("wake").hidden, true);
  page.viewers[0].fire("screenoff");
  page.viewers[0].fire("disconnect", { code: 1006 });
  await settle();
  assert.equal(page.element("wake").hidden, true);
  assert.equal(page.element("wake-note").hidden, true);
});

test("a control server's Wake does not ask for the setting", () => {
  const page = loadPage({ search: "?server=x10", listing: listing(false) });
  page.viewers[0].fire("screenoff");
  assert.equal(page.element("wake").hidden, false);
  page.element("wake").click();
  assert.deepEqual(page.viewers[0].keys, [[0xffe1, "ShiftLeft"]]);
  assert.deepEqual(page.fetched, []);
});

test("a server value that is not a bmc-targets.ini name connects nowhere", () => {
  for (const search of ["?server=..%2Fx10", "?server=", "?server=x10%0A"]) {
    const page = loadPage({ search });
    assert.equal(page.viewers.length, 0, search);
    assert.equal(page.element("state").textContent, "Unknown BMC server");
    assert.deepEqual(page.states(), ["failed"]);
  }
});

test("a burst of frames is copied only on loss and input waits for a full frame", () => {
  const page = loadPage();
  const viewer = page.viewers[0];
  let copies = 0;
  const canvas = { width: 800, height: 600 };
  page.element("screen").querySelector = () => canvas;
  page.element("still").getContext = () => ({
    drawImage(source) {
      assert.equal(source, canvas);
      copies++;
    },
  });
  for (let i = 0; i < 500; i++) viewer.fire("videoframe", { full: true });
  assert.equal(copies, 0);
  viewer.fire("disconnect", { code: 1006 });
  assert.equal(copies, 1);
  assert.equal(page.element("waiting").hidden, false);
  page.runTimer();
  const next = page.viewers[1];
  assert.equal(next.viewOnly, true);
  next.fire("videoframe", { full: false });
  assert.equal(page.element("waiting").hidden, false);
  next.fire("videoframe", { full: true });
  assert.equal(page.element("waiting").hidden, true);
  assert.equal(next.viewOnly, false);
  assert.deepEqual(page.states(), ["active", "buffering", "active"]);
});

test("repeated losses eventually release the dashboard", () => {
  const page = loadPage();
  page.viewers[0].fire("videoframe", { full: true });
  for (let i = 0; i < 5; i++) {
    page.viewers[i].fire("disconnect", { code: 1006 });
    if (i < 4) page.runTimer();
  }
  assert.equal(page.states().at(-1), "failed");
  assert.equal(page.element("waiting").hidden, true);
});

test("a takeover during a retry discards the frozen screen", () => {
  const page = loadPage();
  page.viewers[0].fire("videoframe", { full: true });
  page.viewers[0].fire("disconnect", { code: 1006 });
  page.runTimer();
  page.viewers[1].fire("disconnect", { code: 4010 });
  assert.equal(page.element("waiting").hidden, true);
  assert.equal(page.element("still").width, 0);
  assert.deepEqual(page.states(), ["active", "buffering", "busy"]);
  assert.deepEqual(page.delays(), []);
});

test("a named read-only viewer stays read-only across a buffered reconnect", () => {
  const page = loadPage({ search: "?server=x9-lab&view_only=1" });
  page.viewers[0].fire("videoframe", {full: true});
  assert.equal(page.viewers[0].viewOnly, true);
  page.viewers[0].fire("disconnect", {code: 1006});
  page.runTimer();
  const next = page.viewers[1];
  assert.equal(next.url, "wss://kvm.lab/bmc-vnc?server=x9-lab");
  assert.equal(next.viewOnly, true);
  next.fire("videoframe", {full: true});
  assert.equal(next.viewOnly, true);
  assert.equal(page.element("waiting").hidden, true);
  assert.match(page.element("state").textContent, /view only/);
});

// The canvas the viewer draws into carries kvmCompleteFrame once a full frame was decoded;
// web/console_frames.js shares the canvas only while the mark is set.
function pageWithCanvas() {
  const page = loadPage();
  const canvas = { width: 1024, height: 768 };
  page.element("screen").querySelector = () => canvas;
  page.element("still").getContext = () => ({ drawImage() {} });
  return { page, canvas, viewer: page.viewers[0] };
}

test("only a full frame marks the console canvas as shareable", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, undefined);
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
});

test("resizing stops frame sharing before the next tile and until coverage is complete", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  viewer.fire("frameinvalidated");
  assert.equal(canvas.kvmCompleteFrame, false);
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, false);
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, false);
});

test("a sleeping display invalidates the shared frame until a new full frame is decoded", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  // The image stays painted while the display sleeps, but it must no longer be shared.
  viewer.fire("screenoff");
  assert.equal(canvas.kvmCompleteFrame, false);
  // Tiles alone do not re-arm it; the next complete frame after the wake does.
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, false);
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  // A second sleep invalidates it again.
  viewer.fire("screenoff");
  assert.equal(canvas.kvmCompleteFrame, false);
});

test("an incomplete framebuffer after a resize invalidates the shared frame until redrawn", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  // After a resize the RFB layer drops its latch: partial updates report full false again.
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, false);
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, false);
  // The next complete frame re-arms sharing.
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
});

// A never-completed framebuffer was never shareable: early tiles leave the mark unset.
test("early partial updates before the first full frame leave the canvas unshared", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: false });
  assert.equal(canvas.kvmCompleteFrame, undefined);
});

test("a dropped session invalidates the shared frame even though its canvas is gone", () => {
  const { page, canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  // noVNC drops the canvas from #screen before reporting the disconnect.
  page.element("screen").querySelector = () => null;
  viewer.fire("disconnect", { code: 1006, clean: false });
  assert.equal(canvas.kvmCompleteFrame, false);
  // The reconnect draws into a fresh canvas, which starts unmarked either way.
  page.runTimer();
  const next = page.viewers[1];
  const fresh = { width: 1024, height: 768 };
  page.element("screen").querySelector = () => fresh;
  next.fire("videoframe", { full: false });
  assert.equal(fresh.kvmCompleteFrame, undefined);
  assert.equal(canvas.kvmCompleteFrame, false);
  next.fire("videoframe", { full: true });
  assert.equal(fresh.kvmCompleteFrame, true);
});

test("a takeover invalidates the shared frame", () => {
  const { canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  viewer.fire("disconnect", { code: 4009, clean: true });
  assert.equal(canvas.kvmCompleteFrame, false);
});

test("hiding the tab invalidates the shared frame, and it stays invalid while hidden", () => {
  const { page, canvas, viewer } = pageWithCanvas();
  viewer.fire("videoframe", { full: true });
  assert.equal(canvas.kvmCompleteFrame, true);
  page.setHidden(true);
  assert.equal(canvas.kvmCompleteFrame, false);
  // The late disconnect of the torn-down viewer changes nothing.
  viewer.fire("disconnect", { code: 1006, clean: false });
  assert.equal(canvas.kvmCompleteFrame, false);
});

// The console page and the dashboard's console_frames.js meet only at the canvas element:
// the page marks it, the dashboard reads the mark. This drives both ends through one
// canvas, the way the browser would.
function sharedFrameHarness() {
  const { page, canvas, viewer } = pageWithCanvas();
  canvas.toBlob = (resolve) => resolve("jpeg");
  const frame = { hidden: false, src: "https://kvm.lab/bmc-console.html#1",
    getAttribute: () => null,
    contentDocument: { querySelector: (sel) => (sel === "#screen canvas" ? canvas : null) } };
  const posted = [];
  const source = fs.readFileSync(path.join(__dirname, "../../web/console_frames.js"), "utf8");
  const context = { module: { exports: {} }, Promise, encodeURIComponent, String,
    document: { hidden: false, getElementById: (id) => (id === "bmc-video" ? frame : null) },
    fetch: async (url, options) => { posted.push({ url, body: options.body }); return { status: 200 }; } };
  vm.runInNewContext(source, context);
  return { page, canvas, viewer, posted, share: context.module.exports.share };
}

test("active, asleep for 40 s, awake: the shared frame stops and resumes with the video", async () => {
  const { viewer, posted, share } = sharedFrameHarness();
  // An active decoder can share identical pixels, but a timer alone cannot refresh them.
  viewer.fire("connect");
  viewer.fire("videoframe", { full: true });
  await share();
  assert.equal(posted.length, 1);
  await share();
  assert.equal(posted.length, 1);
  viewer.fire("videoframe", { full: true });
  await share();
  assert.equal(posted.length, 2);

  // The display sleeps. The last image stays painted, but no tick may upload it anymore:
  // nothing new reaches the hub, so its copy ages out of the freshness window by itself.
  viewer.fire("screenoff");
  for (let tick = 0; tick < 10; tick += 1) await share();  // 40 s of 4 s ticks
  assert.equal(posted.length, 2);

  // The display wakes. Tiles alone do not resume sharing; the next full frame does.
  viewer.fire("videoframe", { full: false });
  await share();
  assert.equal(posted.length, 2);
  viewer.fire("videoframe", { full: true });
  await share();
  assert.equal(posted.length, 3);
  assert.equal(posted[2].url, "/hub/api/console/frame");
});

test("an upload encoding when the display fell asleep is dropped, not sent", async () => {
  const { viewer, canvas, posted, share } = sharedFrameHarness();
  viewer.fire("videoframe", { full: true });
  let finish = null;
  canvas.toBlob = (resolve) => { finish = resolve; };
  const done = share();
  // The display sleeps while the pre-sleep image is still being encoded.
  viewer.fire("screenoff");
  finish("jpeg");
  await done;
  assert.equal(posted.length, 0);
  // The hub still gets the video once the display is awake and drawing again.
  canvas.toBlob = (resolve) => resolve("jpeg");
  viewer.fire("videoframe", { full: true });
  await share();
  assert.equal(posted.length, 1);
});

test("waking on the same canvas before encoding finishes cannot revive a sleeping generation", async () => {
  const { viewer, canvas, posted, share } = sharedFrameHarness();
  viewer.fire("videoframe", { full: true });
  let finish;
  canvas.toBlob = (resolve) => { finish = resolve; };
  const pending = share();
  viewer.fire("screenoff");
  viewer.fire("videoframe", { full: true });
  finish("pre-sleep");
  await pending;
  assert.equal(posted.length, 0);
  canvas.toBlob = (resolve) => resolve("awake");
  await share();
  assert.equal(posted[0].body, "awake");
});
