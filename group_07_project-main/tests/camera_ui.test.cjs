const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const CAMERA_HTML = fs.readFileSync(path.join(__dirname, "../web/camera.html"), "utf8");
const CAMERA_JS = fs.readFileSync(path.join(__dirname, "../web/camera.js"), "utf8");

function makeElement(id) {
  const listeners = {};
  return {
    id,
    textContent: "",
    hidden: false,
    muted: false,
    srcObject: null,
    dataset: {},
    attrs: {},
    pausedCalls: 0,
    playCalls: 0,
    listeners,
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    pause() { this.pausedCalls += 1; },
    play() { this.playCalls += 1; return Promise.resolve(); },
    requestFullscreen() { return Promise.resolve(); },
  };
}

function loadViewer(fetchImpl) {
  const nodes = {};
  for (const id of ["camera-video", "camera-stage", "camera-badge", "camera-status", "camera-pause", "camera-mute", "camera-fullscreen"]) {
    nodes[id] = makeElement(id);
  }
  const docListeners = {};
  const winListeners = {};
  const peers = [];

  class FakePeerConnection {
    constructor() {
      this.iceGatheringState = "complete";
      this.connectionState = "new";
      this.transceivers = [];
      this.closed = false;
      this.localDescription = null;
      this.remoteDescription = null;
      this.ontrack = null;
      this.onconnectionstatechange = null;
      peers.push(this);
    }
    addTransceiver(kind, opts) { this.transceivers.push({ kind, opts }); }
    async createOffer() { return { type: "offer", sdp: "v=0 offer" }; }
    async setLocalDescription(desc) { this.localDescription = desc; }
    async setRemoteDescription(desc) { this.remoteDescription = desc; }
    close() { this.closed = true; }
  }

  class FakeMediaStream {
    constructor() { this.tracks = []; }
    addTrack(track) { this.tracks.push(track); }
  }

  const context = vm.createContext({
    URL,
    Promise,
    setTimeout: () => 1,
    clearTimeout: () => {},
    MediaStream: FakeMediaStream,
    RTCPeerConnection: FakePeerConnection,
    location: { href: "https://hub.example/camera.html" },
    fetch: fetchImpl,
    addEventListener(type, fn) { (winListeners[type] ||= []).push(fn); },
    document: {
      fullscreenElement: null,
      getElementById: (id) => nodes[id] || null,
      addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
      exitFullscreen() {},
    },
  });
  context.window = context;
  vm.runInContext(CAMERA_JS, context);
  const viewer = context.kvmCamera.startCameraViewer();
  return { nodes, peers, winListeners, docListeners, context, viewer };
}

test("camera.html omits native video controls, timestamp, and scrubber markup", () => {
  const videoTag = CAMERA_HTML.match(/<video\b[^>]*>/);
  assert.ok(videoTag, "video element exists");
  assert.doesNotMatch(videoTag[0], /\bcontrols\b/);
  assert.match(videoTag[0], /\bautoplay\b/);
  assert.match(videoTag[0], /\bmuted\b/);
  assert.match(videoTag[0], /\bplaysinline\b/);
  assert.doesNotMatch(CAMERA_HTML, /type="range"/);
  assert.doesNotMatch(CAMERA_HTML, /timestamp|duration|currentTime/i);
  assert.doesNotMatch(CAMERA_HTML, /<header class="topbar"/);
});

test("camera viewer negotiates video+audio WHEP, pauses/resumes live, toggles mute, and tears down cleanly", async () => {
  const requests = [];
  const { nodes, peers, winListeners } = loadViewer(async (url, opts) => {
    requests.push({ url, method: opts.method, credentials: opts.credentials });
    if (opts.method === "POST") {
      return {
        ok: true,
        status: 201,
        headers: { get: (name) => (name === "Location" ? "/whep/webcam/whep/session-1" : null) },
        text: async () => "v=0 answer",
      };
    }
    return { ok: true, status: 200 };
  });

  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(peers.length, 1);
  assert.deepEqual(
    peers[0].transceivers.map((t) => [t.kind, t.opts.direction]),
    [["video", "recvonly"], ["audio", "recvonly"]],
  );
  assert.equal(requests[0].url, "/whep/webcam/whep");
  assert.equal(requests[0].method, "POST");
  assert.equal(requests[0].credentials, "same-origin");
  assert.equal(nodes["camera-video"].muted, true);
  assert.equal(nodes["camera-mute"].textContent, "Unmute");

  peers[0].connectionState = "connected";
  peers[0].onconnectionstatechange();
  assert.equal(nodes["camera-badge"].textContent, "Live");
  assert.equal(nodes["camera-badge"].dataset.tone, "live");
  assert.equal(nodes["camera-status"].hidden, true);

  // Pause freezes video without showing any timestamp.
  nodes["camera-pause"].listeners.click[0]();
  assert.equal(nodes["camera-video"].pausedCalls, 1);
  assert.equal(nodes["camera-pause"].textContent, "Resume");
  assert.equal(nodes["camera-badge"].textContent, "Paused");

  // Resume returns immediately to live when still connected.
  nodes["camera-pause"].listeners.click[0]();
  assert.equal(nodes["camera-video"].playCalls, 1);
  assert.equal(nodes["camera-pause"].textContent, "Pause");
  assert.equal(nodes["camera-badge"].textContent, "Live");

  // Mute button toggles audio state.
  nodes["camera-mute"].listeners.click[0]();
  assert.equal(nodes["camera-video"].muted, false);
  assert.equal(nodes["camera-mute"].textContent, "Mute");

  // Closing the tab closes the peer connection and DELETEs the WHEP session.
  winListeners.pagehide[0]();
  assert.equal(peers[0].closed, true);
  assert.equal(requests[1].method, "DELETE");
  assert.equal(requests[1].url, "https://hub.example/whep/webcam/whep/session-1");
});

test("resolveSessionUrl refuses foreign origins and paths outside /whep/webcam/", () => {
  const { context } = loadViewer(async () => ({ ok: false, status: 404 }));
  assert.equal(
    context.kvmCamera.resolveSessionUrl("/whep/webcam/whep/abc"),
    "https://hub.example/whep/webcam/whep/abc",
  );
  assert.equal(context.kvmCamera.resolveSessionUrl("/whep/hdmi/whep/abc"), null);
  assert.equal(context.kvmCamera.resolveSessionUrl("https://evil.example/whep/webcam/x"), null);
});
