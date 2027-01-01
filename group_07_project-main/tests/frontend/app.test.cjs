const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const appSource = fs.readFileSync(path.join(__dirname, "../../web/app.js"), "utf8");
// The pages load capture_eligibility.js before app.js, and app.js reads its captureEligibility;
// the harness mirrors that order.
const captureEligibilitySource = fs.readFileSync(path.join(__dirname, "../../web/capture_eligibility.js"), "utf8");

class FakeElement {
  constructor(tagName = "div", id = "") {
    this.tagName = tagName.toUpperCase();
    this.id = id;
    this._textContent = "";
    this._innerHTML = "";
    this._className = "";
    this.children = [];
    this.listeners = new Map();
    this.attributes = new Map();
    this.style = {};
    this.disabled = false;
    this.checked = false;
    this.files = [];
    this._value = "";
    this.onclick = null;
    this.type = "";
    this.resetCalls = 0;
    this.title = "";
    this.elements = { namedItem: (name) => this.fields?.[name] || null };
    this._syncClassList();
  }

  get className() { return this._className; }
  set className(value) {
    this._className = String(value || "");
    this._syncClassList();
  }
  _syncClassList() {
    const tokens = new Set(this._className.split(/\s+/).filter(Boolean));
    this.classList = {
      add: (...names) => { names.forEach((name) => tokens.add(name)); this._className = [...tokens].join(" "); },
      remove: (...names) => { names.forEach((name) => tokens.delete(name)); this._className = [...tokens].join(" "); },
      contains: (name) => tokens.has(name),
      toggle: (name, force) => {
        const shouldAdd = force === undefined ? !tokens.has(name) : Boolean(force);
        if (shouldAdd) tokens.add(name); else tokens.delete(name);
        this._className = [...tokens].join(" ");
        return shouldAdd;
      },
    };
  }
  get textContent() { return this._textContent; }
  set textContent(value) {
    this._textContent = String(value ?? "");
    this.children = [];
    this._innerHTML = "";
  }
  get innerText() { return this.textContent; }
  set innerText(value) { this.textContent = value; }
  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) {
    this._innerHTML = String(value ?? "");
    this._textContent = this._innerHTML.replace(/<[^>]*>/g, "");
    this.children = [];
  }
  get value() {
    if (this.tagName === "SELECT" && this._value === "" && this.children.length) {
      return this.children.find((child) => child.selected)?.value ?? this.children[0].value;
    }
    return this._value;
  }
  set value(value) { this._value = String(value ?? ""); }
  get options() { return this.children; }
  addEventListener(type, callback) {
    const listeners = this.listeners.get(type) || [];
    listeners.push(callback);
    this.listeners.set(type, listeners);
  }
  async fire(type, properties = {}) {
    const event = makeEvent(type, { target: this, ...properties });
    const results = [];
    if (type === "click" && typeof this.onclick === "function") results.push(this.onclick(event));
    for (const callback of this.listeners.get(type) || []) results.push(callback(event));
    await Promise.all(results.map((result) => Promise.resolve(result)));
    return event;
  }
  appendChild(child) { this.children.push(child); return child; }
  append(...children) { children.forEach((child) => this.appendChild(child)); }
  replaceChildren(...children) { this.children = [...children]; }
  setAttribute(name, value) { this.attributes.set(name, String(value)); }
  querySelector(selector) {
    if (selector === 'button[type="submit"]' || selector === "button[type='submit']") return this.submitButton || null;
    return null;
  }
  reset() {
    this.resetCalls += 1;
    for (const field of Object.values(this.fields || {})) field.value = "";
  }
}

function makeEvent(type, properties = {}) {
  return {
    type,
    defaultPrevented: false,
    propagationStopped: false,
    preventDefault() { this.defaultPrevented = true; },
    stopPropagation() { this.propagationStopped = true; },
    ...properties,
  };
}

function response(data, { ok = true, status = ok ? 200 : 500, text = null } = {}) {
  return {
    ok,
    status,
    async json() {
      if (data instanceof Error) throw data;
      return data;
    },
    async text() { return text ?? String(data ?? ""); },
  };
}

function makeForm(fields) {
  const form = new FakeElement("form");
  form.fields = Object.fromEntries(Object.entries(fields).map(([name, value]) => [name, { value }]));
  form.submitButton = new FakeElement("button");
  form.submitButton.type = "submit";
  return form;
}

function createHarness(fetchOverride, { immediateTimerDelays = [1000], consoleHidden = false, extraIds = [], hash = "", windowProps = {} } = {}) {
  const ids = [
    "video", "bmc-video", "bmc-video-note", "video-source", "capture-area", "capture-status", "scroll-sensitivity-slider", "scroll-sensitivity-value",
    "invert-scroll", "toggle-panel", "close-panel", "control-panel", "panel-overlay", "fileInput",
    "upload-btn", "uploadStatus", "fileList", "eject-btn", "boot-image-list", "boot-source-status",
    "refresh-boot-images", "boot-current-image", "boot-clear-selection", "netboot-service-status", "netboot-service-details", "netboot-toggle",
    "boot-upload-form", "boot-url-form", "boot-iscsi-form", "boot-ipxe-form", "boot-local-form", "boot-local-filename",
    "ip-display", "connection-status", "refresh-drives", "mount-drive", "unmount-drive",
    "drive-select", "drive-status", "drive-availability", "client-cmd-win", "client-cmd-linux", "copy-cmd-win", "copy-cmd-linux",
    "boot-upload-file", "absolute-pointer", "absolute-pointer-note", "keyboard-leds",
  ];
  const elements = new Map([...ids, ...extraIds].map((id) => [id, new FakeElement(id === "video" ? "video" : id.endsWith("-form") ? "form" : id === "bmc-server" ? "select" : "div", id)]));
  if (consoleHidden) {
    const consoleView = new FakeElement("main", "console-view");
    consoleView.hidden = true;
    elements.set("console-view", consoleView);
  }
  const byId = (id) => elements.get(id) || null;
  byId("video-source").value = "auto";
  const documentListeners = new Map();
  const sockets = [];
  const peerConnections = [];
  const calls = [];
  const alerts = [];
  const confirms = [];
  const timers = new Map();
  let timerId = 0;

  const fileInput = byId("boot-upload-file");
  const uploadFields = {};
  byId("boot-upload-form").fields = uploadFields;
  byId("boot-upload-form").submitButton = new FakeElement("button");
  byId("boot-upload-form").submitButton.type = "submit";
  const urlForm = makeForm({ name: "", url: "" });
  const iscsiForm = makeForm({ name: "", target: "" });
  const ipxeForm = makeForm({ name: "", url: "" });
  const localForm = makeForm({ name: "", filename: "" });
  elements.set("boot-url-form", urlForm);
  elements.set("boot-iscsi-form", iscsiForm);
  elements.set("boot-ipxe-form", ipxeForm);
  elements.set("boot-local-form", localForm);

  const captureArea = byId("capture-area");
  const document = {
    body: new FakeElement("body"),
    pointerLockElement: null,
    getElementById: byId,
    querySelector(selector) { return selector === ".status-indicator" ? (this.statusIndicator ||= new FakeElement("span")) : null; },
    createElement(tagName) { return new FakeElement(tagName); },
    addEventListener(type, callback) {
      const listeners = documentListeners.get(type) || [];
      listeners.push(callback);
      documentListeners.set(type, listeners);
    },
    dispatchEvent(event) {
      for (const callback of documentListeners.get(event.type) || []) callback(event);
    },
    async fire(type, properties = {}) {
      const event = makeEvent(type, properties);
      const results = (documentListeners.get(type) || []).map((callback) => callback(event));
      await Promise.all(results.map((result) => Promise.resolve(result)));
      return event;
    },
    exitPointerLock() {
      this.pointerLockElement = null;
      for (const listener of documentListeners.get("pointerlockchange") || []) listener(makeEvent("pointerlockchange"));
    },
  };
  captureArea.requestPointerLock = () => {
    document.pointerLockElement = captureArea;
    for (const listener of documentListeners.get("pointerlockchange") || []) listener(makeEvent("pointerlockchange"));
    return Promise.resolve();
  };

  class FakeWebSocket {
    static OPEN = 1;
    constructor(url) { this.url = url; this.readyState = FakeWebSocket.OPEN; this.sent = []; sockets.push(this); }
    send(value) { this.sent.push(JSON.parse(value)); }
  }
  class FakePeerConnection {
    constructor() {
      this.connectionState = "new";
      this.localDescription = null;
      this.remoteDescription = null;
      this.transceivers = [];
      peerConnections.push(this);
    }
    addTransceiver(kind, options) { this.transceivers.push({ kind, options }); }
    async createOffer() { return { type: "offer", sdp: "offer-sdp" }; }
    async setLocalDescription(description) { this.localDescription = description; }
    async setRemoteDescription(description) { this.remoteDescription = description; }
    close() { this.closed = true; }
  }
  class FakeFormData {
    constructor() { this.values = []; }
    append(...args) { this.values.push(args); }
  }

  const defaultFetch = async (url, options = {}) => {
    const normalizedUrl = String(url);
    calls.push({ url: normalizedUrl, options });
    if (fetchOverride) {
      const override = await fetchOverride(normalizedUrl, options, calls);
      if (override !== undefined) return override;
    }
    if (normalizedUrl === "/api/ip") return response({ ip: "192.0.2.10" });
    if (normalizedUrl.endsWith("/hdmi/whep")) return response(null, { text: "answer-sdp" });
    if (normalizedUrl === "hid_mappings.csv") return response(null, { text: "# fixture\nKeyA,4\nKeyB,5\n" });
    if (normalizedUrl === "/api/files") return response([]);
    if (normalizedUrl === "/api/drives") return response({ connected: true, drives: [] });
    if (normalizedUrl === "/api/boot-images") return response({
      images: [
        { id: "rescue", name: "Rescue", filename: "rescue.iso", source: "upload", size: 1024 },
        { id: "missing", name: "Missing", available: false, availability: "missing", source: "local" },
      ],
      localFiles: [{ filename: "offline.img", size: 2048 }, { filename: "folder/file.img", size: 1 }],
    });
    if (normalizedUrl === "/api/boot/current") return response({ image: null });
    if (normalizedUrl === "/api/netboot") return response({ enabled: true, host: "192.0.2.10", imageCount: 1, imageRoot: "/srv/boot" });
    if (normalizedUrl === "/api/boot/select") return response({ current: { id: "rescue", name: "Rescue", source: "upload" } });
    if (normalizedUrl === "/api/boot/clear") return response({ status: "ok", currentId: "" });
    if (normalizedUrl === "/api/boot-images/upload/start") return response({ uploadId: "upload/one", chunkSize: 4 });
    if (normalizedUrl.startsWith("/api/boot-images/upload/chunk?")) {
      const chunk = options.body;
      const query = new URLSearchParams(normalizedUrl.split("?")[1]);
      return response({ received: Number(query.get("offset")) + chunk.size });
    }
    if (normalizedUrl === "/api/boot-images/upload/complete") return response({ image: { id: "uploaded", name: "Test disk" } });
    if (normalizedUrl === "/api/boot-images/import") return response({ image: { id: "imported", name: "Imported image" } });
    if (normalizedUrl === "/api/power") return response({});
    if (normalizedUrl === "/api/mount" || normalizedUrl === "/api/unmount" || normalizedUrl === "/api/mount_file" || normalizedUrl === "/api/delete" || normalizedUrl === "/api/upload") return response({});
    return response({ message: `Unexpected request: ${normalizedUrl}` }, { ok: false, status: 404 });
  };

  const windowListeners = new Map();
  const window = {
    ...windowProps,
    addEventListener(type, callback) { windowListeners.set(type, [...(windowListeners.get(type) || []), callback]); },
    fire(type) { for (const callback of windowListeners.get(type) || []) callback({ type }); },
    post(data, { source, origin = "http://kvm.local:8000" } = {}) {
      for (const callback of windowListeners.get("message") || []) callback({ type: "message", data, source, origin });
    },
  };
  const context = {
    document,
    window,
    CustomEvent: class { constructor(type, options) { this.type = type; this.detail = options?.detail; } },
    location: { hostname: "kvm.local", host: "kvm.local:8000", origin: "http://kvm.local:8000", hash },
    URL,
    URLSearchParams,
    fetch: defaultFetch,
    WebSocket: FakeWebSocket,
    RTCPeerConnection: FakePeerConnection,
    FormData: FakeFormData,
    navigator: { clipboard: { async writeText() {} } },
    confirm: (message) => { confirms.push(message); return true; },
    alert: (message) => alerts.push(message),
    console: { log() {}, error() {} },
    setTimeout: (callback, delay) => {
      const id = ++timerId;
      timers.set(id, { callback, delay });
      if (immediateTimerDelays.includes(delay)) queueMicrotask(callback);
      return id;
    },
    clearTimeout: (id) => timers.delete(id),
  };
  vm.runInNewContext(captureEligibilitySource, context, { filename: "web/capture_eligibility.js" });
  vm.runInNewContext(appSource, context, { filename: "web/app.js" });
  const ready = documentListeners.get("DOMContentLoaded")[0];
  ready();

  async function settle() {
    for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setImmediate(resolve));
  }
  return { document, elements, byId, calls, sockets, peerConnections, alerts, confirms, timers, settle, context, fileInput, window };
}

function latestSocket(harness) { return harness.sockets[harness.sockets.length - 1]; }
function requestCalls(harness, url) { return harness.calls.filter((call) => call.url === url); }

test("HID capture gates keyboard and mouse input, maps reports, scales scroll, and releases state on exit", async () => {
  const h = createHarness();
  await h.settle();
  const socket = latestSocket(h);
  assert.equal(socket.url, "ws://kvm.local:8000/control");

  const ignored = await h.document.fire("keydown", { code: "KeyA" });
  assert.equal(ignored.defaultPrevented, false);
  assert.equal(socket.sent.length, 0);

  const lockRequest = await h.byId("capture-area").fire("mousedown", { button: 0 });
  assert.equal(lockRequest.defaultPrevented, true);
  assert.equal(h.document.pointerLockElement, h.byId("capture-area"));
  assert.match(h.byId("capture-status").innerHTML, /Capturing/);

  const keyDown = await h.document.fire("keydown", { code: "KeyA" });
  assert.equal(keyDown.defaultPrevented, true);
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [4, 0, 0, 0, 0, 0] });
  await h.document.fire("keydown", { code: "ControlLeft" });
  assert.equal(socket.sent.at(-1).modifiers, 1);
  await h.document.fire("keyup", { code: "KeyA" });
  await h.document.fire("keyup", { code: "ControlLeft" });
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });

  await h.document.fire("mousedown", { button: 2 });
  assert.equal(socket.sent.at(-1).buttons, 2);
  // Motion is summed and sent on the next 8 ms flush, split into ±127 steps.
  const beforeMotion = socket.sent.length;
  await h.document.fire("mousemove", { movementX: 7, movementY: -3 });
  await h.document.fire("mousemove", { movementX: 300, movementY: 0.6 });
  assert.equal(socket.sent.length, beforeMotion);
  const flush = [...h.timers.entries()].find(([, timer]) => timer.delay === 8);
  h.timers.delete(flush[0]);
  flush[1].callback();
  assert.deepEqual(socket.sent.slice(beforeMotion).map((sent) => [sent.movementX, sent.movementY, sent.buttons]),
                   [[127, -2, 2], [127, 0, 2], [53, 0, 2]]);
  // A button change sends pending motion first.
  await h.document.fire("mousemove", { movementX: 5, movementY: 0.4 });
  await h.document.fire("mouseup", { button: 2 });
  assert.deepEqual(socket.sent.slice(-2).map((sent) => [sent.eventType, sent.movementX, sent.buttons]),
                   [["mousemove", 5, 2], ["mouseup", undefined, 0]]);
  assert.equal([...h.timers.values()].some((timer) => timer.delay === 8), false);
  await h.document.fire("mousedown", { button: 2 });
  h.byId("scroll-sensitivity-slider").value = "250";
  await h.byId("scroll-sensitivity-slider").fire("input", { target: h.byId("scroll-sensitivity-slider") });
  await h.document.fire("wheel", { deltaX: 4, deltaY: -8, deltaZ: 2 });
  assert.deepEqual([socket.sent.at(-1).deltaX, socket.sent.at(-1).deltaY, socket.sent.at(-1).deltaZ], [0.1, -0.2, 0.05]);
  h.byId("invert-scroll").checked = true;
  await h.byId("invert-scroll").fire("change", { target: h.byId("invert-scroll") });
  await h.document.fire("wheel", { deltaX: 4, deltaY: -8, deltaZ: 2 });
  assert.deepEqual([socket.sent.at(-1).deltaX, socket.sent.at(-1).deltaY, socket.sent.at(-1).deltaZ], [-0.1, 0.2, -0.05]);

  const beforeOutsideKey = socket.sent.length;
  await h.byId("capture-area").fire("mouseleave");
  const outsideKey = await h.document.fire("keydown", { code: "KeyB" });
  assert.equal(outsideKey.defaultPrevented, false);
  assert.equal(socket.sent.length, beforeOutsideKey);
  await h.byId("capture-area").fire("mouseenter");
  await h.document.fire("mousedown", { button: 0 });
  await h.document.fire("keydown", { code: "KeyB" });

  const exit = await h.document.fire("keydown", { code: "KeyP", ctrlKey: true, altKey: true, shiftKey: true });
  assert.equal(exit.defaultPrevented, true);
  assert.equal(h.document.pointerLockElement, null);
  assert.equal(h.byId("capture-area").classList.contains("capturing"), false);
  assert.deepEqual(socket.sent.at(-2), { type: "mouse", buttons: 0, eventType: "mouseup" });
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });
});

test("absolute pointer is offered by the input emulator and places the cursor on the video", async () => {
  const h = createHarness();
  await h.settle();
  const socket = latestSocket(h);
  const checkbox = h.byId("absolute-pointer");
  const leds = h.byId("keyboard-leds");
  const status = (input) => h.document.dispatchEvent({ type: "console:status", detail: { observation: { input } } });
  const flush = () => {
    const timer = [...h.timers.entries()].find(([, item]) => item.delay === 8);
    h.timers.delete(timer[0]);
    timer[1].callback();
  };

  status({ transport: "uart", ready: true, state: "ready", emulator: { absolute_pointer: true,
           leds: { num_lock: true, caps_lock: false, scroll_lock: true } } });
  assert.equal(checkbox.disabled, false);
  assert.equal(leds.hidden, false);
  assert.equal(leds.textContent, "Lock keys: Num · Scroll");

  // A 100x100 picture letterboxed in a 200x100 element: 50 px bars left and right.
  const video = h.byId("video");
  video.videoWidth = 100;
  video.videoHeight = 100;
  video.getBoundingClientRect = () => ({ left: 0, top: 0, width: 200, height: 100 });

  checkbox.checked = true;
  await checkbox.fire("change", { target: checkbox });
  assert.equal(h.byId("capture-area").classList.contains("absolute"), true);
  const before = socket.sent.length;
  const start = await h.byId("capture-area").fire("mousedown", { button: 0 });
  assert.equal(start.defaultPrevented, true);
  assert.equal(start.propagationStopped, true);  // the click that starts capture is not a click on the target
  assert.equal(h.document.pointerLockElement, null);
  assert.equal(h.byId("capture-area").classList.contains("capturing"), true);
  assert.equal(socket.sent.length, before);

  await h.document.fire("mousemove", { clientX: 90, clientY: 10 });
  await h.document.fire("mousemove", { clientX: 100, clientY: 25 });
  assert.equal(socket.sent.length, before);
  flush();
  assert.deepEqual(socket.sent.slice(before), [{ type: "mouse_abs", buttons: 0, x: 16384, y: 8192 }]);
  // On the bars the last position on the picture is kept.
  await h.document.fire("mousedown", { button: 0, clientX: 20, clientY: 50 });
  assert.deepEqual(socket.sent.at(-1), { type: "mouse_abs", buttons: 1, x: 16384, y: 8192 });
  await h.document.fire("wheel", { clientX: 150, clientY: 75, deltaX: 0, deltaY: -8, deltaZ: 0 });
  assert.deepEqual(socket.sent.at(-1), { type: "mouse_abs", buttons: 1, x: 32767, y: 24575, deltaY: -0.08 });
  // Dragging off the video lets go of the button where the pointer left.
  await h.byId("capture-area").fire("mouseleave");
  assert.deepEqual(socket.sent.at(-1), { type: "mouse_abs", buttons: 0, x: 32767, y: 24575 });
  const outside = socket.sent.length;
  await h.document.fire("mousemove", { clientX: 100, clientY: 50 });
  assert.equal([...h.timers.values()].some((timer) => timer.delay === 8), false);
  assert.equal(socket.sent.length, outside);

  await h.byId("capture-area").fire("mouseenter");
  await h.document.fire("keydown", { code: "KeyA" });
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [4, 0, 0, 0, 0, 0] });
  await h.document.fire("keydown", { code: "KeyP", ctrlKey: true, altKey: true, shiftKey: true });
  assert.equal(h.byId("capture-area").classList.contains("capturing"), false);
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });

  // A stale emulator status still carries the old flag, but it is not current
  // capability evidence: the option goes away before a pointer can rely on it.
  status({ transport: "uart", ready: false, state: "stale", emulator: { absolute_pointer: true,
           leds: { num_lock: true, caps_lock: false, scroll_lock: true } } });
  assert.equal(checkbox.disabled, true);
  assert.equal(checkbox.checked, false);
  assert.equal(h.byId("capture-area").classList.contains("absolute"), false);

  // Without the emulator's absolute pointer the option stays away and relative mode returns.
  status({ transport: "gadget", ready: true });
  assert.equal(checkbox.disabled, true);
  assert.equal(checkbox.checked, false);
  assert.equal(h.byId("capture-area").classList.contains("absolute"), false);
  assert.equal(leds.hidden, true);
  await h.byId("capture-area").fire("mousedown", { button: 0 });
  assert.equal(h.document.pointerLockElement, h.byId("capture-area"));
});

test("keys held when capture ends by Esc or a lost focus are released on the target", async () => {
  const h = createHarness();
  await h.settle();
  const socket = latestSocket(h);
  const released = { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] };

  await h.byId("capture-area").fire("mousedown", { button: 0 });
  await h.document.fire("keydown", { code: "ControlLeft" });
  await h.document.fire("keydown", { code: "KeyA" });
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 1, keys: [4, 0, 0, 0, 0, 0] });
  // Esc: the browser drops pointer lock; the keyups then arrive with capture off.
  h.document.exitPointerLock();
  assert.deepEqual(socket.sent.at(-1), released);
  const afterExit = socket.sent.length;
  await h.document.fire("keyup", { code: "KeyA" });
  await h.document.fire("keyup", { code: "ControlLeft" });
  assert.equal(socket.sent.length, afterExit);

  // Nothing stale comes back on the next capture.
  await h.byId("capture-area").fire("mousedown", { button: 0 });
  await h.document.fire("keydown", { code: "KeyB" });
  assert.deepEqual(socket.sent.at(-1), { type: "keyboard", modifiers: 0, keys: [5, 0, 0, 0, 0, 0] });

  // Alt+Tab away while still captured.
  await h.document.fire("keydown", { code: "ShiftLeft" });
  h.window.fire("blur");
  assert.deepEqual(socket.sent.at(-1), released);
  const afterBlur = socket.sent.length;
  h.window.fire("blur");
  assert.equal(socket.sent.length, afterBlur);
});

test("a dropped keyboard and mouse socket is reopened with backoff and says so meanwhile", async () => {
  const h = createHarness(undefined, { immediateTimerDelays: [] });
  await h.settle();
  const first = latestSocket(h);
  const fireRetry = (delay) => {
    const entry = [...h.timers.entries()].find(([, timer]) => timer.delay === delay);
    assert.ok(entry, `a reconnect is scheduled at ${delay} ms`);
    h.timers.delete(entry[0]);
    entry[1].callback();
  };

  first.onclose({ code: 1006, reason: "" });
  await h.settle();
  assert.match(h.byId("capture-status").innerHTML, /Input disconnected · reconnecting/);
  assert.equal(h.calls.some((call) => call.url === "/api/auth/me"), true);
  fireRetry(1000);
  assert.equal(h.sockets.length, 2);
  // Still down: the next try waits twice as long.
  h.sockets[1].onclose({ code: 1006, reason: "" });
  await h.settle();
  fireRetry(2000);
  assert.equal(h.sockets.length, 3);
  const reopened = latestSocket(h);
  assert.equal(reopened.url, "ws://kvm.local:8000/control");
  reopened.onopen();
  assert.deepEqual(reopened.sent, [{ type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] }]);
  assert.doesNotMatch(h.byId("capture-status").innerHTML, /disconnected/);

  // A successful open resets the backoff; input flows on the new socket.
  reopened.onclose({ code: 1006, reason: "" });
  await h.settle();
  fireRetry(1000);
  latestSocket(h).onopen();
  await h.byId("capture-area").fire("mousedown", { button: 0 });
  await h.document.fire("keydown", { code: "KeyA" });
  assert.deepEqual(latestSocket(h).sent.at(-1), { type: "keyboard", modifiers: 0, keys: [4, 0, 0, 0, 0, 0] });
});

test("a keyboard and mouse socket closed by an expired session goes to the login page", async () => {
  let expired = false;
  const h = createHarness(async (url) => (expired && url === "/api/auth/me" ? response({}, { ok: false, status: 401 }) : undefined),
                          { immediateTimerDelays: [] });
  await h.settle();
  expired = true;
  const replaced = [];
  h.context.location.replace = (url) => replaced.push(url);
  latestSocket(h).onclose({ code: 1006, reason: "" });
  await h.settle();
  assert.deepEqual(replaced, ["/login.html?next=/"]);
  assert.equal([...h.timers.values()].some((timer) => timer.delay === 1000), false);
});

test("a viewer gets no keyboard and mouse socket and cannot change media", async () => {
  const h = createHarness(async (url) => (url === "/api/auth/me" ? response({ user: "carol", role: "viewer" }) : undefined),
                          { immediateTimerDelays: [] });
  await h.settle();
  assert.equal(h.sockets.some((socket) => socket.url.endsWith("/control")), false);
  assert.equal(h.byId("upload-btn").disabled, true);
  assert.equal(h.byId("eject-btn").disabled, true);
});

test("WHEP negotiates receive-only video, attaches tracks, and updates connection state", async () => {
  const h = createHarness(undefined, { immediateTimerDelays: [] });
  await h.settle();
  assert.equal(h.peerConnections.length, 1);
  const pc = h.peerConnections[0];
  assert.equal(JSON.stringify(pc.transceivers), JSON.stringify([{ kind: "video", options: { direction: "recvonly" } }]));
  assert.equal(JSON.stringify(pc.localDescription), JSON.stringify({ type: "offer", sdp: "offer-sdp" }));
  assert.equal(JSON.stringify(pc.remoteDescription), JSON.stringify({ type: "answer", sdp: "answer-sdp" }));

  const whepRequest = h.calls.find((call) => call.url === "/whep/hdmi/whep");
  assert.equal(whepRequest.options.method, "POST");
  assert.equal(whepRequest.options.body, "offer-sdp");
  assert.equal(whepRequest.options.headers["Content-Type"], "application/sdp");

  const stream = { id: "video-stream" };
  pc.ontrack({ streams: [stream] });
  assert.equal(h.byId("video").srcObject, stream);

  pc.connectionState = "connected";
  pc.onconnectionstatechange();
  assert.equal(h.byId("connection-status").innerText, "Connected");
  assert.equal(h.document.statusIndicator.classList.contains("connected"), true);
  pc.connectionState = "failed";
  pc.onconnectionstatechange();
  assert.equal(h.byId("connection-status").innerText, "Disconnected");
  assert.equal(h.document.statusIndicator.classList.contains("connected"), false);
  assert.deepEqual([...h.timers.values()].map((timer) => timer.delay), [1000]);
});

test("rack landing defers WHEP and closes it when the console is left", async () => {
  const h = createHarness(undefined, { consoleHidden: true, immediateTimerDelays: [] });
  await h.settle();
  assert.equal(h.peerConnections.length, 0);
  h.byId("console-view").hidden = false;
  await h.document.fire("rack:view", { detail: { view: "console" } });
  await h.settle();
  assert.equal(h.peerConnections.length, 1);
  h.byId("console-view").hidden = true;
  await h.document.fire("rack:view", { detail: { view: "rack" } });
  assert.equal(h.peerConnections[0].closed, true);
  assert.equal(h.byId("video").srcObject, null);
  assert.equal(h.timers.size, 0);
});

// The BMC console page reports from its frame; load is the number in its URL fragment.
function bmcReport(h, state, { load = "1", source = h.byId("bmc-video").contentWindow, origin, detail } = {}) {
  h.window.post({ type: "bmc-video", state, load, ...(detail ? { detail } : {}) }, { source, origin });
}

test("BMC source replaces capture video only once the BMC console draws a frame", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  assert.equal(frame.src, "/bmc-console.html#1");
  assert.equal(h.peerConnections.length, 1, "capture video runs while the BMC console connects");
  assert.equal(h.peerConnections[0].closed, undefined);
  assert.equal(h.document.body.classList.contains("bmc-video-active"), false);
  bmcReport(h, "active");
  assert.equal(h.peerConnections[0].closed, true);
  assert.equal(frame.hidden, false);
  assert.equal(h.document.body.classList.contains("bmc-video-active"), true);
});

test("a BMC console whose host display is asleep is shown, so its Wake button can be used", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  bmcReport(h, "asleep");
  assert.equal(frame.hidden, false);
  assert.equal(frame.src, "/bmc-console.html#1");
  assert.equal(h.document.body.classList.contains("bmc-video-active"), true);
  assert.equal(h.peerConnections[0].closed, true);
});

for (const state of ["failed", "busy", "no-frame"]) {
  test(`a BMC console that reports ${state} hands the screen back to capture video`, async () => {
    const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
      { immediateTimerDelays: [] });
    await h.settle();
    const frame = h.byId("bmc-video");
    frame.contentWindow = {};
    bmcReport(h, "active");
    assert.equal(h.peerConnections.length, 1);
    bmcReport(h, state);
    await h.settle();
    assert.equal(frame.src, "about:blank");
    assert.equal(frame.hidden, true);
    assert.equal(h.document.body.classList.contains("bmc-video-active"), false);
    assert.match(h.byId("bmc-video-note").textContent,
      state === "busy" ? /someone else has this BMC's console open/ : state === "no-frame" ? /sent no picture/ : /connection dropped/);
    assert.equal(h.peerConnections.length, 2, "capture video restarts");
    assert.equal(h.peerConnections[1].closed, undefined);
  });
}

test("BMC console reports from another window, origin or load are ignored", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  bmcReport(h, "active", { source: {} });
  bmcReport(h, "active", { origin: "https://evil.example" });
  bmcReport(h, "active", { load: "0" });
  bmcReport(h, "active", { load: "" });
  assert.equal(h.peerConnections[0].closed, undefined);
  assert.equal(h.document.body.classList.contains("bmc-video-active"), false);
  bmcReport(h, "active");
  assert.equal(h.document.body.classList.contains("bmc-video-active"), true);
});

test("video source selector keeps capture and can retry a failed BMC viewer", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  const select = h.byId("video-source");
  assert.equal(frame.src, "/bmc-console.html#1");

  select.value = "capture";
  await select.fire("change");
  assert.equal(frame.src, "about:blank");
  bmcReport(h, "active");
  assert.equal(h.document.body.classList.contains("bmc-video-active"), false);

  select.value = "bmc";
  await select.fire("change");
  await h.settle();
  assert.equal(frame.src, "/bmc-console.html#2");
  bmcReport(h, "busy", { load: "2" });
  assert.equal(frame.src, "about:blank");
  select.value = "bmc";
  await select.fire("change");
  await h.settle();
  assert.equal(frame.src, "/bmc-console.html#3");
});

test("unready BMC source explains why capture stays selected", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready"
    ? response(null, { ok: false, status: 503 }) : undefined, { immediateTimerDelays: [] });
  await h.settle();
  assert.match(h.byId("bmc-video-note").textContent, /BMC video unavailable/);
  assert.equal(h.byId("bmc-video").src || "", "");
  h.byId("video-source").value = "capture";
  await h.byId("video-source").fire("change");
  assert.equal(h.byId("bmc-video-note").hidden, true);
});

// kvm-bmc-video serving two BMCs: the X10 may be operated, the X9 only watched.
const TWO_BMCS = { servers: [{ name: "x10", access: "control", view_only: false },
  { name: "x9-lab", access: "read", view_only: true }], default: "x9-lab" };
const STAGE_IDS = ["bmc-server", "bmc-server-label", "stage-empty", "stage-target", "stage-source", "stage-check",
  "stage-capture", "stage-retry"];

// A fetch stub for the bridge: its server list, and each server's readiness from ready (name -> response).
function bridge(ready, list = TWO_BMCS) {
  return (url) => {
    if (url === "/bmc-video-servers") return list instanceof Error ? Promise.reject(list) : response(list);
    const match = /^\/bmc-video-ready(?:\?server=(.*))?$/.exec(url);
    if (!match) return undefined;
    const answer = ready[match[1] ? decodeURIComponent(match[1]) : ""];
    return typeof answer === "function" ? answer() : answer || response(null, { ok: false, status: 404 });
  };
}

test("the console shows the server the rack names, checks that server, and follows a new selection", async () => {
  let releaseX10;
  const x10Ready = new Promise((resolve) => { releaseX10 = () => resolve(response(null)); });
  const h = createHarness(bridge({ "x10": () => x10Ready, "x9-lab": response(null) }), {
    immediateTimerDelays: [], extraIds: STAGE_IDS, hash: "#console=x10",
    windowProps: { rackConsoleMachine: { machine: "x9-lab", loaded: true } } });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  assert.deepEqual(h.calls.filter((call) => call.url.startsWith("/bmc-video")).map((call) => call.url),
    ["/bmc-video-servers", "/bmc-video-ready?server=x10"]);
  // The X10's answer is late: the operator has moved on to the X9, so it opens nothing.
  h.context.location.hash = "#console=x9-lab";
  h.window.fire("hashchange");
  await h.settle();
  releaseX10();
  await h.settle();
  assert.equal(frame.src, "/bmc-console.html?server=x9-lab&view_only=1#1");
  assert.equal(frame.attributes.get("data-server"), "x9-lab");
  assert.equal(h.byId("bmc-server").value, "x9-lab");
  assert.equal(h.byId("bmc-server-label").hidden, false);
  assert.deepEqual(h.byId("bmc-server").options.map((option) => option.textContent),
    ["Hub capture / default BMC", "x10", "x9-lab (view only)"]);
  await h.document.fire("console:status", {detail: {observation: {hardware: {capture_device: false}}}});
  assert.deepEqual(h.byId("bmc-server").options.map(option => option.textContent),
    ["x10", "x9-lab (view only)"]);
  assert.equal(h.byId("bmc-server").value, "x9-lab");
  bmcReport(h, "active");
  assert.match(h.byId("capture-status").textContent, /View only: keyboard and mouse do not reach x9-lab/);
  assert.equal(h.byId("connection-status").innerText, "BMC console · x9-lab");
  assert.equal(h.byId("stage-empty").hidden, true);
  // Back to the X10 from the picker: the X9's viewer goes, the X10's comes, with control.
  h.byId("bmc-server").value = "x10";
  await h.byId("bmc-server").fire("change");
  await h.settle();
  assert.equal(h.context.location.hash, "#console=x10");
  assert.equal(frame.src, "/bmc-console.html?server=x10#2");
  assert.equal(h.document.body.classList.contains("bmc-video-active"), false);
});

test("two BMCs and no default: the page asks for one instead of calling BMC video unavailable", async () => {
  const h = createHarness(bridge({ "x10": response(null), "x9-lab": response(null) }, { ...TWO_BMCS, default: null }),
    { immediateTimerDelays: [], extraIds: STAGE_IDS });
  await h.settle();
  assert.equal(h.calls.some((call) => call.url.startsWith("/bmc-video-ready")), false);
  assert.match(h.byId("bmc-video-note").textContent, /several BMC servers and no default: pick one; capture selected/);
  // Capture is still connecting: the stage does not call itself empty yet.
  assert.equal(h.byId("stage-empty").hidden, true);
  assert.equal(h.byId("bmc-video").src || "", "");
  assert.equal(h.byId("bmc-server-label").hidden, false);
  await h.document.fire("console:status", {detail: {observation: {hardware: {capture_device: false}}}});
  assert.equal(h.byId("bmc-server").options[0].textContent, "Choose a server");
  assert.equal(h.byId("bmc-server").options[0].disabled, true);
  assert.equal(h.byId("stage-target").textContent, "No server selected");
  h.byId("bmc-server").value = "x10";
  await h.byId("bmc-server").fire("change");
  await h.settle();
  assert.equal(h.byId("bmc-video").src, "/bmc-console.html?server=x10#1");
});

test("a server the IP-KVM is not cabled to gets no capture video or keyboard, and the stage says why", async () => {
  let x10 = response(null, { ok: false, status: 503 });
  const h = createHarness(bridge({ "x10": () => x10 }), {
    immediateTimerDelays: [], extraIds: STAGE_IDS, hash: "#console=x10",
    windowProps: { rackConsoleMachine: { machine: "x9-lab", loaded: true } } });
  await h.settle();
  assert.equal(h.peerConnections.length, 0, "capture video would show the X9 as the X10");
  const area = h.byId("capture-area");
  assert.equal(area.classList.contains("input-blocked"), true);
  const click = await area.fire("mousedown");
  assert.equal(click.defaultPrevented, true);
  assert.equal(h.document.pointerLockElement, null);
  assert.match(h.byId("capture-status").textContent, /Keyboard and mouse off: The hub's HDMI capture and keyboard are cabled to x9-lab, not x10/);
  assert.equal(h.byId("stage-empty").hidden, false);
  assert.equal(h.byId("stage-target").textContent, "x10");
  assert.equal(h.byId("stage-source").textContent, "x10's BMC video");
  assert.match(h.byId("stage-check").textContent, /^Couldn't connect at .*: the BMC did not answer the hub's check \(HTTP 503\)$/);
  assert.equal(h.byId("stage-capture").textContent, "The hub's HDMI capture and keyboard are cabled to x9-lab, not x10");
  assert.match(h.byId("bmc-video-note").textContent, /^BMC video unavailable\.$/);
  // The BMC came back: Retry asks again and opens it.
  x10 = response(null);
  await h.byId("stage-retry").fire("click");
  await h.settle();
  assert.equal(h.byId("bmc-video").src, "/bmc-console.html?server=x10#1");
  assert.equal(h.byId("stage-check").textContent, "Connecting to x10's BMC video…");
  h.byId("bmc-video").contentWindow = {};
  bmcReport(h, "connected");
  assert.equal(h.byId("stage-check").textContent, "Connected. Waiting up to 20 seconds for the first video frame…");
  bmcReport(h, "partial");
  assert.match(h.byId("stage-check").textContent, /Receiving partial updates/);
  assert.equal(h.byId("stage-empty").hidden, false);
  bmcReport(h, "no-frame", { detail: "only partial video updates arrived in 20 s" });
  assert.match(h.byId("stage-check").textContent, /^Connected, but only partial video updates/);
  // Marked in the rack as the console's machine, the X10 gets capture and the keyboard back.
  await h.document.fire("rack:console-machine", { detail: { machine: "x10", loaded: true } });
  await h.settle();
  assert.equal(area.classList.contains("input-blocked"), false);
  assert.equal(h.peerConnections.length, 1);
});

// The console the operator opened for x9-lab (view only, not on the hub's capture) sat on
// "Available at …; connecting…" with nothing saying how far it got or why it stopped.
test("a view-only server's console says how far it got in plain words, and why it stopped", async () => {
  const h = createHarness(bridge({ "x9-lab": response(null) }), {
    immediateTimerDelays: [], extraIds: STAGE_IDS, hash: "#console=x9-lab",
    windowProps: { rackConsoleMachine: { machine: "@console", loaded: true } } });
  await h.settle();
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  assert.equal(frame.src, "/bmc-console.html?server=x9-lab&view_only=1#1");
  assert.equal(h.byId("stage-empty").hidden, false);
  assert.equal(h.byId("stage-source").textContent, "x9-lab's BMC video (view only)");
  assert.equal(h.byId("stage-check").textContent, "Connecting to x9-lab's BMC video…");
  assert.equal(h.byId("stage-capture").textContent,
    "The hub's HDMI capture and keyboard are cabled to another machine, not x9-lab");
  // Each step the page reports restarts the watchdog; a page that then goes silent is given up on.
  const watchdogs = () => [...h.timers.entries()].filter(([, timer]) => timer.delay === 60000);
  bmcReport(h, "connecting");
  bmcReport(h, "connected");
  assert.equal(h.byId("stage-check").textContent, "Connected. Waiting up to 20 seconds for the first video frame…");
  assert.equal(watchdogs().length, 1);
  const [id, timer] = watchdogs()[0];
  h.timers.delete(id);
  timer.callback();
  await h.settle();
  assert.equal(frame.src, "about:blank");
  assert.match(h.byId("stage-check").textContent, /^Couldn't connect at .*: the BMC console page stopped answering$/);
  assert.equal(h.byId("bmc-video-note").textContent, "BMC video unavailable: the BMC console page stopped answering.");
  // Retry opens it again; this time the page passes on the bridge's reason.
  await h.byId("stage-retry").fire("click");
  await h.settle();
  assert.equal(frame.src, "/bmc-console.html?server=x9-lab&view_only=1#2");
  bmcReport(h, "failed", { load: "2", detail: "the BMC's web login failed" });
  await h.settle();
  assert.match(h.byId("stage-check").textContent, /: the BMC's web login failed$/);
  assert.equal(watchdogs().length, 0);
});

test("a drawn BMC console stops the watchdog and shares its last picture as it closes", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  let closing = 0;
  h.document.addEventListener("bmc:closing", () => { closing += 1; });
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  bmcReport(h, "active");
  assert.equal([...h.timers.values()].some((timer) => timer.delay === 60000), false);
  assert.equal(closing, 0);
  h.byId("video-source").value = "capture";
  await h.byId("video-source").fire("change");
  assert.equal(frame.src, "about:blank");
  assert.equal(closing, 1);
});

test("blocking input during pointer lock stops the keyboard before the lock is released", async () => {
  const h = createHarness(bridge({ "x10": response(null, { ok: false, status: 503 }) }), {
    immediateTimerDelays: [], extraIds: STAGE_IDS, hash: "#console=x10",
    windowProps: { rackConsoleMachine: { machine: "x10", loaded: true } } });
  await h.settle();
  const socket = latestSocket(h);
  await h.byId("capture-area").fire("mousedown", { button: 0 });
  assert.equal(h.document.pointerLockElement, h.byId("capture-area"));
  // A real browser reports leaving pointer lock later, not inside exitPointerLock().
  let released = null;
  h.document.exitPointerLock = function () { released = () => { this.pointerLockElement = null; }; };
  await h.document.fire("rack:console-machine", { detail: { machine: "x9-lab", loaded: true } });
  assert.notEqual(released, null);
  const before = socket.sent.length;
  const key = await h.document.fire("keydown", { code: "KeyA" });
  assert.equal(key.defaultPrevented, false);
  assert.equal(socket.sent.length, before, "a key reached the X9 while the X10 was selected");
  released();
});

test("a pointer lock granted after input was blocked does not start capture", async () => {
  const h = createHarness(bridge({ "x10": response(null, { ok: false, status: 503 }) }), {
    immediateTimerDelays: [], extraIds: STAGE_IDS, hash: "#console=x10",
    windowProps: { rackConsoleMachine: { machine: "x10", loaded: true } } });
  await h.settle();
  const socket = latestSocket(h);
  const area = h.byId("capture-area");
  // The browser grants the lock later; meanwhile the rack says the IP-KVM went to another machine.
  let grant = null;
  area.requestPointerLock = () => {
    grant = () => h.document.fire("pointerlockchange");
    return Promise.resolve();
  };
  await area.fire("mousedown", { button: 0 });
  await h.document.fire("rack:console-machine", { detail: { machine: "x9-lab", loaded: true } });
  h.document.pointerLockElement = area;
  await grant();
  assert.equal(h.document.pointerLockElement, null, "the late lock was not given back");
  const before = socket.sent.length;
  const key = await h.document.fire("keydown", { code: "KeyA" });
  assert.equal(key.defaultPrevented, false);
  assert.equal(socket.sent.length, before, "a key reached the X9 while the X10 was selected");
});

test("with no capture device, the empty stage says so instead of staying black", async () => {
  const h = createHarness((url) => {
    if (url === "/whep/hdmi/whep") return response(null, { ok: false, status: 503 });
    return bridge({ "": response(null, { ok: false, status: 503 }) }, new Error("offline"))(url);
  }, { immediateTimerDelays: [], extraIds: STAGE_IDS });
  await h.settle();
  await h.document.fire("console:status", { detail: { observation: { hardware: { capture_device: false } } } });
  assert.equal(h.byId("stage-empty").hidden, false);
  assert.equal(h.byId("stage-target").textContent, "No server selected");
  assert.equal(h.byId("stage-source").textContent, "The default server's BMC video, the hub's HDMI capture");
  assert.equal(h.byId("stage-capture").textContent, "No video capture device is detected on the hub");
  assert.match(h.byId("stage-check").textContent, /^Couldn't connect at .*: the BMC did not answer the hub's check \(HTTP 503\)$/);
});

test("remote-only capture with no local device keeps the picker and never claims a missing camera", async () => {
  const h = createHarness((url) => {
    if (url === "/whep/hdmi/whep") return response(null, { ok: false, status: 503 });
    return bridge({ "": response(null, { ok: false, status: 503 }) })(url);
  }, { immediateTimerDelays: [], extraIds: STAGE_IDS });
  await h.settle();
  // Two evidence pieces that arrive together on a remote-only hub: the probe is empty by design,
  // and video health says the pipeline is a configured remote one with no frames yet.
  const observation = {
    hardware: { capture_device: false },
    video_health: { ok: false, capture_mode: "remote", capture_mode_state: "configured", frame_freshness: "missing" },
  };
  await h.document.fire("console:status", { detail: { observation } });
  // The hub capture option survives: the pipeline is recovering, not absent.
  assert.match(h.byId("bmc-server").options[0].textContent, /^Hub capture/);
  assert.equal(h.byId("bmc-server").options[0].disabled, false);
  // The stage blames the pipeline, never a missing camera.
  const captureLine = h.byId("stage-capture").textContent;
  assert.doesNotMatch(captureLine, /No video capture device/);
  assert.equal(h.byId("stage-target").textContent === "No server selected" ||
               h.byId("stage-target").textContent.length > 0, true);
  // Once frames arrive the same evidence reads fresh; in webcam mode it reads unavailable.
  await h.document.fire("console:status", { detail: { observation: {
    hardware: { capture_device: false },
    video_health: { ok: true, capture_mode: "remote", capture_mode_state: "configured", frame_freshness: "fresh" },
  } } });
  assert.doesNotMatch(h.byId("stage-capture").textContent, /No video capture device/);
  await h.document.fire("console:status", { detail: { observation: {
    hardware: { capture_device: false },
    video_health: { ok: true, capture_mode: "webcam", capture_mode_state: "configured", frame_freshness: "fresh" },
  } } });
  assert.equal(h.byId("bmc-server").options.some((option) => /^Hub capture/.test(option.textContent)), false,
    "a webcam pipeline is never server capture");
  // The probe never moves through any of this (false throughout): eligibility flips alone must
  // re-render the picker. Back to a configured remote pipeline, hub capture returns.
  await h.document.fire("console:status", { detail: { observation: {
    hardware: { capture_device: false },
    video_health: { ok: true, capture_mode: "remote", capture_mode_state: "configured", frame_freshness: "fresh" },
  } } });
  assert.match(h.byId("bmc-server").options[0].textContent, /^Hub capture/);
});

test("a BMC still being checked is asked again a few times, then left alone", async () => {
  const h = createHarness(bridge({ "x9-lab": response(null, { ok: false, status: 503, text: "Still checking the BMC iKVM" }) }),
    { immediateTimerDelays: [], extraIds: STAGE_IDS });
  await h.settle();
  const checks = () => requestCalls(h, "/bmc-video-ready?server=x9-lab").length;
  assert.equal(checks(), 1);
  assert.match(h.byId("bmc-video-note").textContent, /Still checking/);
  for (let round = 2; round <= 5; round += 1) {
    const [id, timer] = [...h.timers].find(([, entry]) => entry.delay === 3000);
    h.timers.delete(id);
    timer.callback();
    await h.settle();
    assert.equal(checks(), round);
  }
  assert.equal([...h.timers.values()].some((entry) => entry.delay === 3000), false);
});

test("WHEP errors expose failed connection state and schedule a retry", async () => {
  const h = createHarness((url) => {
    if (url === "/whep/hdmi/whep") return response(null, { ok: false, status: 503 });
    return undefined;
  }, { immediateTimerDelays: [] });
  await h.settle();
  assert.equal(h.byId("connection-status").innerText, "Connection failed");
  assert.equal(h.document.statusIndicator.classList.contains("connected"), false);
  assert.equal(h.calls.filter((call) => call.url === "/whep/hdmi/whep").length, 1);
  assert.deepEqual([...h.timers.values()].map((timer) => timer.delay), [1000]);

  // Each further failure waits twice as long, and the address is not looked up again.
  for (const expected of [2000, 4000]) {
    const [id, timer] = [...h.timers.entries()][0];
    h.timers.delete(id);
    timer.callback();
    await h.settle();
    assert.deepEqual([...h.timers.values()].map((pending) => pending.delay), [expected]);
  }
  assert.equal(h.calls.filter((call) => call.url === "/whep/hdmi/whep").length, 3);
  assert.equal(h.calls.filter((call) => call.url === "/api/ip").length, 1);
});

test("USB file controls upload, mount, eject, and delete with their expected payloads", async () => {
  const h = createHarness();
  await h.settle();
  const fileInput = h.byId("fileInput");
  fileInput.files = [{ name: "disk.iso", size: 10 }];
  await h.byId("upload-btn").fire("click");
  await h.settle();
  assert.equal(requestCalls(h, "/api/upload").length, 1, JSON.stringify(h.calls.map((call) => call.url)));
  assert.equal(fileInput.value, "");

  const mountFile = h.calls.find((call) => call.url === "/api/mount_file");
  assert.equal(mountFile, undefined);
  const deleteButton = h.byId("fileList");
  assert.match(deleteButton.innerHTML, /No images uploaded yet/);

  const filesHarness = createHarness((url, options) => {
    if (url === "/api/files") return response(["rescue.img"]);
    if (url === "/api/mount_file") return response({ mounted: "rescue.img" });
    if (url === "/api/delete") return response({});
    return response({});
  });
  await filesHarness.settle();
  const row = filesHarness.byId("fileList").children[0];
  const actions = row.children[1];
  await actions.children[0].fire("click");
  await filesHarness.settle();
  assert.deepEqual(JSON.parse(requestCalls(filesHarness, "/api/mount_file")[0].options.body), { filename: "rescue.img" });
  await filesHarness.byId("eject-btn").fire("click");
  await filesHarness.settle();
  assert.deepEqual(JSON.parse(requestCalls(filesHarness, "/api/mount_file").at(-1).options.body), { filename: "" });
  await actions.children[1].fire("click");
  await filesHarness.settle();
  assert.deepEqual(JSON.parse(requestCalls(filesHarness, "/api/delete")[0].options.body), { filename: "rescue.img" });
  assert.equal(filesHarness.alerts.length, 0);
});

test("a USB image list or delete that fails is shown as an error, not as an empty list", async () => {
  const withFiles = async (files) => {
    const h = createHarness((url) => {
      if (url === "/api/files") return files;
      if (url === "/api/delete") return response(new Error("not JSON"), { ok: false, status: 500 });
      return undefined;
    });
    await h.settle();
    return h;
  };

  const failed = (await withFiles(response({ error: "x" }, { ok: false, status: 500 }))).byId("fileList");
  assert.equal(failed.children.length, 1);
  assert.equal(failed.children[0].textContent, "Error loading files: x");
  assert.doesNotMatch(failed.innerHTML, /No images uploaded yet/);
  const expired = (await withFiles(response(new Error("not JSON"), { ok: false, status: 401 }))).byId("fileList");
  assert.equal(expired.children[0].textContent, "Error loading files: HTTP 401");
  // A body that is not a list is not an empty list either.
  const odd = (await withFiles(response({ unexpected: true }))).byId("fileList");
  assert.equal(odd.children[0].textContent, "Error loading files: HTTP 200");

  const h = await withFiles(response(["rescue.img"]));
  await h.byId("fileList").children[0].children[1].children[1].fire("click");
  await h.settle();
  assert.equal(h.byId("uploadStatus").textContent, "Error deleting file: HTTP 500");
});

test("copying a client command twice in a row still brings the copy icon back", async () => {
  const h = createHarness(undefined, { immediateTimerDelays: [] });
  await h.settle();
  const button = h.byId("copy-cmd-win");
  button.innerHTML = "<svg>copy</svg>";
  await button.fire("click");
  await h.settle();
  assert.match(button.innerHTML, /polyline/);
  await button.fire("click");
  await h.settle();
  for (const [id, timer] of [...h.timers.entries()].filter(([, timer]) => timer.delay === 2000)) {
    h.timers.delete(id);
    timer.callback();
  }
  assert.equal(button.innerHTML, "<svg>copy</svg>");
  assert.equal(button.style.color, "");
});

test("an image mount or eject that fails is reported as an error, not success", async () => {
  let reply = null;
  const h = createHarness((url) => {
    if (url === "/api/files") return response(["rescue.img"]);
    if (url === "/api/mount_file") return reply;
    return response({});
  });
  await h.settle();
  const status = h.byId("uploadStatus");

  reply = response({ status: "error", error: "media_unchanged", input: "ready",
                     message: "The media could not be changed; the previous media is still attached" },
                   { ok: false, status: 500 });
  await h.byId("fileList").children[0].children[1].children[0].fire("click");
  await h.settle();
  assert.equal(status.className, "status-message error");
  assert.equal(status.textContent,
    "Mount failed: The media could not be changed; the previous media is still attached");

  reply = response({ status: "error", error: "usb_gadget_unavailable",
                     message: "No USB gadget is set up on this board; check kvm-usb.service" },
                   { ok: false, status: 503 });
  await h.byId("eject-btn").fire("click");
  await h.settle();
  assert.equal(status.className, "status-message error");
  assert.equal(status.textContent, "Eject failed: No USB gadget is set up on this board; check kvm-usb.service");

  // A reply without a JSON body still names the failure.
  reply = response(new Error("not JSON"), { ok: false, status: 502 });
  await h.byId("eject-btn").fire("click");
  await h.settle();
  assert.equal(status.textContent, "Eject failed: HTTP 502");
});

test("a mount that loses the keyboard and mouse reads as mounted, not as failed", async () => {
  let reply = null;
  const h = createHarness((url) => {
    if (url === "/api/files") return response(["rescue.img"]);
    if (url === "/api/mount_file") return reply;
    return response({});
  });
  await h.settle();
  const status = h.byId("uploadStatus");

  reply = response({ status: "error", error: "input_offline", input: "offline", mounted: "rescue.img",
                     message: "The image was mounted, but the keyboard and mouse did not come back" },
                   { ok: false, status: 500 });
  await h.byId("fileList").children[0].children[1].children[0].fire("click");
  await h.settle();
  assert.equal(status.className, "status-message error");
  assert.equal(status.textContent, "Mounted: rescue.img, but the keyboard and mouse did not come back");

  reply = response({ status: "error", error: "input_offline", input: "offline", mounted: "",
                     message: "The drive was ejected, but the keyboard and mouse did not come back" },
                   { ok: false, status: 500 });
  await h.byId("eject-btn").fire("click");
  await h.settle();
  assert.equal(status.textContent, "Drive ejected, but the keyboard and mouse did not come back");
});

test("network drives render status, mount selected path, and unmount", async () => {
  let mounted = false;
  const h = createHarness((url) => {
    if (url === "/api/drives") return response({ connected: true, mounted, drives: [{ path: "E:\\", label: "Archive" }] });
    if (url === "/api/mount" || url === "/api/unmount") return response({});
    return response({});
  });
  await h.settle();
  const select = h.byId("drive-select");
  assert.equal(h.byId("drive-status").textContent, "Connected");
  assert.equal(h.byId("client-cmd-linux").textContent,
    "sudo usb_client --server wss://kvm.local:8000/ws/client --token-file hub-token.txt --ca-file hub-ca.crt");
  assert.equal(select.options[0].textContent, "Archive — E:\\");
  select.value = "E:\\";
  await h.byId("mount-drive").fire("click");
  await h.settle();
  assert.deepEqual(JSON.parse(requestCalls(h, "/api/mount")[0].options.body), { path: "E:\\" });
  assert.equal(h.byId("drive-status").textContent, "Mount requested");
  mounted = true;
  await h.byId("refresh-drives").fire("click");
  await h.settle();
  assert.equal(h.byId("drive-status").textContent, "Mounted");
  await h.byId("unmount-drive").fire("click");
  await h.settle();
  assert.equal(requestCalls(h, "/api/unmount").length, 1);
  assert.equal(h.byId("drive-status").textContent, "Unmount requested");
  mounted = false;
  await h.byId("refresh-drives").fire("click");
  await h.settle();
  assert.equal(h.byId("drive-status").textContent, "Connected");
});

function driveListHarness(state) {
  return createHarness((url) => url === "/api/drives" ? response(state.pending
    ? { available: true, connected: true, mounted: false, pending: true, drives: [] }
    : { available: true, connected: true, mounted: false, pending: false,
      drives: [{ path: "/dev/sdc", label: "Install stick" }] }) : undefined);
}

// Drive list retries wait 1500 ms, so the harness never runs them by itself.
function driveListRetries(h) {
  return [...h.timers.entries()].filter(([, timer]) => timer.delay === 1500);
}

async function fireDriveListRetry(h) {
  const retries = driveListRetries(h);
  assert.equal(retries.length, 1);
  h.timers.delete(retries[0][0]);
  retries[0][1].callback();
  await h.settle();
}

test("network drives wait for a new client's own list before offering a mount", async () => {
  const state = { pending: true };
  const h = driveListHarness(state);
  await h.settle();
  assert.equal(h.byId("drive-status").textContent, "Waiting for drive list");
  assert.equal(h.byId("drive-select").options[0].textContent, "(waiting for the client's drive list)");
  assert.equal(h.byId("mount-drive").disabled, true);
  // Refreshing by hand replaces the scheduled retry instead of adding one.
  await h.byId("refresh-drives").fire("click");
  await h.settle();
  assert.equal(driveListRetries(h).length, 1);
  state.pending = false;
  await fireDriveListRetry(h);
  assert.equal(h.byId("drive-status").textContent, "Connected");
  assert.equal(h.byId("drive-select").options[0].textContent, "Install stick — /dev/sdc");
  assert.equal(h.byId("mount-drive").disabled, false);
  assert.equal(driveListRetries(h).length, 0);
});

test("network drives stop asking after five retries until refreshed by hand", async () => {
  const state = { pending: true };
  const h = driveListHarness(state);
  await h.settle();
  for (let i = 0; i < 5; i += 1) await fireDriveListRetry(h);
  assert.equal(requestCalls(h, "/api/drives").length, 6);
  assert.equal(driveListRetries(h).length, 0);
  assert.equal(h.byId("mount-drive").disabled, true);
  await h.byId("refresh-drives").fire("click");
  await h.settle();
  await fireDriveListRetry(h);
  assert.equal(requestCalls(h, "/api/drives").length, 8);
});

test("network drive mount names the client it listed and re-lists once another client took over", async () => {
  let client = 1;
  const h = createHarness((url) => {
    if (url === "/api/drives") return response(client === 1
      ? { available: true, connected: true, mounted: false, pending: false, client: 1,
        drives: [{ path: "/dev/sdb", label: "Backup disk" }] }
      : { available: true, connected: true, mounted: false, pending: true, client: 2, drives: [] });
    if (url === "/api/mount") return response({ error: "The disk client has changed; refresh the drive list" },
      { ok: false, status: 409 });
    return undefined;
  });
  await h.settle();
  // Client 2 replaces client 1 while the page still shows client 1's list.
  client = 2;
  h.byId("drive-select").value = "/dev/sdb";
  await h.byId("mount-drive").fire("click");
  await h.settle();
  assert.deepEqual(JSON.parse(requestCalls(h, "/api/mount")[0].options.body), { path: "/dev/sdb", client: 1 });
  assert.equal(h.alerts.length, 1);
  assert.match(h.alerts[0], /disk client has changed/);
  assert.equal(requestCalls(h, "/api/drives").length, 2);
  assert.equal(h.byId("drive-status").textContent, "Waiting for drive list");
  assert.equal(h.byId("drive-select").options[0].textContent, "(waiting for the client's drive list)");
  assert.equal(h.byId("mount-drive").disabled, true);
});

test("network drive mount re-lists when the client no longer offers the drive", async () => {
  let drives = [{ path: "/dev/sdb", label: "Backup disk" }, { path: "/dev/sdc", label: "Stick" }];
  const h = createHarness((url) => {
    if (url === "/api/drives") return response({ available: true, connected: true, mounted: false, pending: false,
      client: 1, drives });
    if (url === "/api/mount") return response({ error: "unlisted",
      message: "That drive is not in the disk client's list; refresh the drive list" }, { ok: false, status: 409 });
    return undefined;
  });
  await h.settle();
  // The stick is unplugged while the page still shows it.
  drives = [{ path: "/dev/sdb", label: "Backup disk" }];
  h.byId("drive-select").value = "/dev/sdc";
  await h.byId("mount-drive").fire("click");
  await h.settle();
  assert.deepEqual(JSON.parse(requestCalls(h, "/api/mount")[0].options.body), { path: "/dev/sdc", client: 1 });
  assert.equal(h.alerts.length, 1);
  assert.match(h.alerts[0], /no longer in the disk client's list/);
  assert.equal(requestCalls(h, "/api/drives").length, 2);
  assert.deepEqual(h.byId("drive-select").options.map((option) => option.value), ["/dev/sdb"]);
});

test("a network drive that did not disconnect cleanly is reported until the next mount", async () => {
  let unflushed = true;
  const h = createHarness((url) => url === "/api/drives" ? response({ available: true, connected: true,
    mounted: false, pending: false, client: 1, drives: [], ...(unflushed ? { unflushed } : {}) }) : undefined);
  await h.settle();
  assert.equal(h.byId("drive-availability").hidden, false);
  assert.match(h.byId("drive-availability").textContent, /latest writes may be lost/);
  unflushed = false;
  await h.byId("refresh-drives").fire("click");
  await h.settle();
  assert.equal(h.byId("drive-availability").hidden, true);
});

test("network drive mount says so when another drive is already mounted", async () => {
  const h = createHarness((url) => {
    if (url === "/api/drives") return response({ available: true, connected: true, mounted: true, pending: false,
      client: 1, drives: [{ path: "/dev/sdb", label: "Backup disk" }, { path: "/dev/sdc", label: "Stick" }] });
    if (url === "/api/mount") return response({ error: "busy",
      message: "A network drive is already mounted or being mounted; unmount it first" },
      { ok: false, status: 409 });
    return undefined;
  });
  await h.settle();
  const before = h.byId("drive-status").textContent;
  h.byId("drive-select").value = "/dev/sdc";
  await h.byId("mount-drive").fire("click");
  await h.settle();
  assert.deepEqual(h.alerts, ["A network drive is already mounted or being mounted; unmount it first"]);
  // The drive list is still this client's, so it is not thrown away.
  assert.equal(requestCalls(h, "/api/drives").length, 1);
  assert.equal(h.byId("drive-status").textContent, before);
});

test("network drive mount is unavailable without the NBD device", async () => {
  const h = createHarness((url) => url === "/api/drives" ?
    response({ available: false, connected: true, mounted: false,
      drives: [{ path: "E:\\", label: "Archive" }] }) : undefined);
  await h.settle();
  assert.equal(h.byId("drive-status").textContent, "Unavailable");
  assert.equal(h.byId("mount-drive").disabled, true);
  assert.match(h.byId("drive-availability").textContent, /\/dev\/nbd0/);
});

test("boot catalog marks unavailable images, selects an available image, and shows service details", async () => {
  const h = createHarness();
  await h.settle();
  const rows = h.byId("boot-image-list").children;
  assert.equal(rows.length, 2);
  assert.match(rows[0].children[0].children[1].textContent, /Uploaded · 1\.0 KB/);
  assert.equal(rows[1].children[1].children[0].disabled, true);
  assert.equal(h.byId("boot-local-filename").options[1].value, "offline.img");
  assert.match(h.byId("netboot-service-details").textContent, /Host: 192\.0\.2\.10/);

  await rows[0].children[1].children[0].fire("click");
  assert.deepEqual(JSON.parse(requestCalls(h, "/api/boot/select")[0].options.body), { id: "rescue" });
  assert.match(h.byId("boot-current-image").textContent, /Rescue · Uploaded/);
  assert.equal(h.byId("boot-image-list").children[0].classList.contains("boot-image-selected"), true);

  // The local-disk restore affordance appears only while a selection exists, and using it
  // posts the clear and hides it again.
  const clearButton = h.byId("boot-clear-selection");
  assert.equal(clearButton.hidden, false);
  await clearButton.fire("click");
  assert.equal(requestCalls(h, "/api/boot/clear").length, 1);
  assert.equal(clearButton.hidden, true);
  assert.match(h.byId("boot-current-image").textContent, /No image selected/);
});

test("a boot catalog kvm-web could not load is named rather than shown as empty", async () => {
  const unloaded = { catalogStatus: "degraded", catalogError: "the file is empty" };
  const h = createHarness((url) => {
    if (url === "/api/netboot") return response({ enabled: true, controlStatus: "idle", imageCount: 0, ...unloaded });
    if (url === "/api/boot-images") return response({ images: [], localFiles: [], ...unloaded });
    if (url === "/api/boot-images/import") {
      return response({ error: "The boot catalog could not be loaded (the file is empty)." }, { ok: false, status: 503 });
    }
    return undefined;
  });
  await h.settle();
  assert.match(h.byId("netboot-service-details").textContent, /^Boot catalog not loaded \(the file is empty\): it is kept unchanged/);
  assert.equal(h.byId("boot-current-image").textContent, "Unknown (boot catalog not loaded)");
  assert.match(h.byId("boot-image-list").children[0].textContent, /^Boot catalog not loaded, so its images are not listed/);
  const form = h.byId("boot-iscsi-form");
  form.fields.target.value = "iscsi:target";
  await form.fire("submit");
  await h.settle();
  assert.match(h.byId("boot-source-status").textContent, /Could not add image: The boot catalog could not be loaded \(the file is empty\)\./);
});

test("netboot toggle sends a boolean and waits for service completion", async () => {
  let enabled = true;
  let controlStatus = "idle";
  const h = createHarness((url, options) => {
    if (url === "/api/netboot" && options.method === "PATCH") {
      assert.deepEqual(JSON.parse(options.body), { enabled: false });
      enabled = false;
      controlStatus = "succeeded";
      return response({ status: "applying", enabled: false });
    }
    if (url === "/api/netboot") return response({ enabled, controlStatus });
    return undefined;
  });
  await h.settle();
  assert.equal(h.byId("netboot-toggle").textContent, "Disable netboot");
  await h.byId("netboot-toggle").fire("click");
  await h.settle();
  assert.equal(requestCalls(h, "/api/netboot").filter((call) => call.options.method === "PATCH").length, 1);
  assert.equal(h.byId("netboot-toggle").textContent, "Enable netboot");
  assert.match(h.byId("boot-source-status").textContent, /Network boot disabled/);
});

test("network boot image upload sends acknowledged chunks in order and completes the upload", async () => {
  const h = createHarness();
  await h.settle();
  const file = {
    name: "disk.raw",
    size: 10,
    slice(start, end) { return { start, end, size: end - start }; },
  };
  h.fileInput.files = [file];
  h.byId("boot-upload-form").fields.name = { value: "Test disk" };
  await h.byId("boot-upload-form").fire("submit");
  const chunks = h.calls.filter((call) => call.url.startsWith("/api/boot-images/upload/chunk?"));
  assert.deepEqual(chunks.map((call) => call.options.body.start), [0, 4, 8]);
  assert.deepEqual(chunks.map((call) => call.options.body.size), [4, 4, 2]);
  assert.equal(requestCalls(h, "/api/boot-images/upload/complete").length, 1);
  const startPayload = JSON.parse(requestCalls(h, "/api/boot-images/upload/start")[0].options.body);
  assert.deepEqual(startPayload, { filename: "disk.raw", name: "Test disk", size: 10 });
  assert.match(h.byId("boot-source-status").textContent, /Test disk uploaded to the catalog\./);
  assert.equal(h.byId("boot-upload-form").submitButton.disabled, false);
});

test("online boot imports poll a streaming download job until its image is ready", async () => {
  const h = createHarness((url, options) => {
    if (url === "/api/boot-images/import" && options.method === "POST") {
      return response({ job: { id: "job /one", status: "downloading", received: 512 } });
    }
    if (url === "/api/boot-images/import/job%20%2Fone") {
      return response({ job: { id: "job /one", status: "completed", image: { id: "online", name: "Online disk" } } });
    }
    return undefined;
  });
  await h.settle();
  const form = h.byId("boot-url-form");
  form.fields.url.value = "https://example.test/disk.iso";
  await form.fire("submit");
  await h.settle();
  assert.equal(requestCalls(h, "/api/boot-images/import/job%20%2Fone").length, 1);
  assert.match(h.byId("boot-source-status").textContent, /Online disk added to the catalog/);
  assert.equal(form.resetCalls, 1);
});

test("boot source forms validate input and submit normalized URL, iSCSI, and local payloads", async () => {
  const h = createHarness();
  await h.settle();
  const urlForm = h.byId("boot-url-form");
  urlForm.fields.url.value = "ftp://example.test/disk.img";
  await urlForm.fire("submit");
  await h.settle();
  assert.match(h.byId("boot-source-status").textContent, /must use HTTP or HTTPS/);
  assert.equal(requestCalls(h, "/api/boot-images/import").length, 0);

  urlForm.fields.url.value = "https://example.test/path/My%20Disk.img";
  await urlForm.fire("submit");
  await h.settle();
  let payload = JSON.parse(requestCalls(h, "/api/boot-images/import").at(-1).options.body);
  assert.deepEqual(payload, { source: "url", name: "My Disk.img", url: "https://example.test/path/My%20Disk.img" });
  assert.equal(urlForm.resetCalls, 1);

  const iscsiForm = h.byId("boot-iscsi-form");
  iscsiForm.fields.target.value = "not-an-iscsi-uri";
  await iscsiForm.fire("submit");
  await h.settle();
  assert.match(h.byId("boot-source-status").textContent, /beginning with iscsi:/);
  iscsiForm.fields.target.value = "ISCSI:192.0.2.20::iqn.test:boot";
  await iscsiForm.fire("submit");
  await h.settle();
  payload = JSON.parse(requestCalls(h, "/api/boot-images/import").at(-1).options.body);
  assert.deepEqual(payload, { source: "iscsi", name: "ISCSI:192.0.2.20::iqn.test:boot", target: "ISCSI:192.0.2.20::iqn.test:boot" });

  const localForm = h.byId("boot-local-form");
  localForm.fields.filename.value = "../escape.img";
  await localForm.fire("submit");
  await h.settle();
  assert.match(h.byId("boot-source-status").textContent, /Select a file from the Pi storage list/);
  localForm.fields.filename.value = "offline.img";
  await localForm.fire("submit");
  await h.settle();
  payload = JSON.parse(requestCalls(h, "/api/boot-images/import").at(-1).options.body);
  assert.deepEqual(payload, { source: "local", name: "offline.img", filename: "offline.img" });
});

test("rescue script form rejects command characters and registers an iPXE chain URL", async () => {
  const h = createHarness();
  await h.settle();
  const form = h.byId("boot-ipxe-form");
  form.fields.name.value = "Alpine rescue";
  form.fields.url.value = "http://192.168.66.1/rescue/alpine/boot.ipxe;reboot";
  await form.fire("submit");
  assert.equal(requestCalls(h, "/api/boot-images/import").length, 0);
  const scriptUrl = "http://192.168.66.1/rescue/alpine/boot.ipxe";
  form.fields.url.value = scriptUrl;
  await form.fire("submit");
  await h.settle();
  assert.deepEqual(JSON.parse(requestCalls(h, "/api/boot-images/import")[0].options.body), {
    source: "ipxe", name: "Alpine rescue", url: scriptUrl,
  });
});

test("boot API failures are rendered as actionable catalog and import messages", async () => {
  const h = createHarness((url) => {
    if (url === "/api/boot-images") return response({ message: "catalog offline" }, { ok: false, status: 503 });
    if (url === "/api/boot-images/import") return response({ detail: "source rejected" }, { ok: false, status: 422 });
    if (url === "/api/boot/current") return response({ image: null });
    if (url === "/api/netboot") return response({ enabled: false });
    return response({});
  });
  await h.settle();
  assert.match(h.byId("boot-image-list").children[0].textContent, /Could not load network boot catalog: catalog offline/);
  const form = h.byId("boot-iscsi-form");
  form.fields.target.value = "iscsi:target";
  await form.fire("submit");
  await h.settle();
  assert.match(h.byId("boot-source-status").textContent, /Could not add image: source rejected/);
  assert.equal(form.submitButton.disabled, false);
});

test("custom USB gadget composition names unmanaged functions instead of a managed profile", async () => {
  const h = createHarness((url) => {
    if (url === "/api/usb/profile") {
      return response({ profile: "custom", actions_enabled: true, unmanaged_functions: ["acm.usb0"] });
    }
  }, { extraIds: ["usb-profile-status", "usb-profile-details"] });
  await h.settle();
  assert.equal(h.byId("usb-profile-status").textContent, "Custom composition");
  assert.match(h.byId("usb-profile-details").textContent, /acm\.usb0/);
  assert.match(h.byId("usb-profile-details").textContent, /refuses to mutate/);
});

test("BMC video takeover stops active HID capture, releases held keys, and keeps BMC capture status", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const socket = latestSocket(h);
  const area = h.byId("capture-area");
  await area.fire("mousedown", { button: 0 });
  assert.equal(h.document.pointerLockElement, area);
  await h.document.fire("keydown", { code: "KeyA" });
  const sentBefore = socket.sent.length;

  let finishUnlock = null;
  h.document.exitPointerLock = function () {
    finishUnlock = async () => {
      this.pointerLockElement = null;
      await this.fire("pointerlockchange");
    };
  };
  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  bmcReport(h, "active");

  assert.notEqual(finishUnlock, null);
  assert.deepEqual(socket.sent[sentBefore], { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });
  const afterRelease = socket.sent.length;
  const key = await h.document.fire("keydown", { code: "KeyB" });
  assert.equal(key.defaultPrevented, false);
  assert.equal(socket.sent.length, afterRelease);

  await finishUnlock();
  assert.equal(h.byId("capture-status").textContent, "Keyboard and mouse are handled by the BMC console");
});

test("leaving the console view stops active HID capture and releases held keys", async () => {
  const h = createHarness(undefined, { immediateTimerDelays: [], extraIds: ["console-view"] });
  await h.settle();
  const socket = latestSocket(h);
  const area = h.byId("capture-area");
  await area.fire("mousedown", { button: 0 });
  assert.equal(h.document.pointerLockElement, area);
  await h.document.fire("keydown", { code: "KeyA" });
  const sentBefore = socket.sent.length;

  h.byId("console-view").hidden = true;
  await h.document.fire("rack:view");

  assert.equal(h.document.pointerLockElement, null);
  assert.deepEqual(socket.sent[sentBefore], { type: "keyboard", modifiers: 0, keys: [0, 0, 0, 0, 0, 0] });
  const afterLeave = socket.sent.length;
  const key = await h.document.fire("keydown", { code: "KeyB" });
  assert.equal(key.defaultPrevented, false);
  assert.equal(socket.sent.length, afterLeave);

  await area.fire("mousedown", { button: 0 });
  assert.equal(h.document.pointerLockElement, null);
});

test("a late pointer lock or click while BMC video is active does not start HID capture", async () => {
  const h = createHarness((url) => url === "/bmc-video-ready" ? response(null) : undefined,
    { immediateTimerDelays: [] });
  await h.settle();
  const socket = latestSocket(h);
  const area = h.byId("capture-area");
  let grant = null;
  let lockRequests = 0;
  area.requestPointerLock = () => {
    lockRequests += 1;
    grant = () => h.document.fire("pointerlockchange");
    return Promise.resolve();
  };
  await area.fire("mousedown", { button: 0 });
  assert.equal(lockRequests, 1);

  const frame = h.byId("bmc-video");
  frame.contentWindow = {};
  bmcReport(h, "active");

  h.document.pointerLockElement = area;
  await grant();
  assert.equal(h.document.pointerLockElement, null);
  const sent = socket.sent.length;
  const key = await h.document.fire("keydown", { code: "KeyA" });
  assert.equal(key.defaultPrevented, false);
  assert.equal(socket.sent.length, sent);

  await area.fire("mousedown", { button: 0 });
  assert.equal(lockRequests, 1);
});
