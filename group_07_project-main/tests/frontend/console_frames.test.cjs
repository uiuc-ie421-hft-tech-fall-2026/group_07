// The dashboard-to-hub frame sharing of web/console_frames.js, with a fake document, canvas
// and fetch: no browser, no hub. The scenarios are the CON02 ones — a frame encoded while its
// console moved to another server, or whose session dropped, must never reach the hub under any
// server's name, while a frame that stayed valid reaches only its own server's endpoint.
const assert = require("node:assert/strict");
const test = require("node:test");

// Reloaded per test: the module keeps its refused/sending state between calls.
function loadSharing() {
  delete require.cache[require.resolve("../../web/console_frames.js")];
  return require("../../web/console_frames.js");
}

// One frame in the document: server/src as app.js set them, contentDocument exposing one canvas.
// toBlob answers through pending so a test controls when encoding finishes.
function harness() {
  const posted = [];
  const pending = [];
  const events = [];
  const state = { forbid: false };
  const canvas = {
    width: 1280, height: 800, kvmCompleteFrame: true,
    toBlob(resolve) { pending.push(resolve); },
  };
  const frame = {
    hidden: false,
    attrs: { "data-server": "" },
    src: "/bmc-console.html#1",
    contentDocument: { querySelector: (selector) => (selector === "#screen canvas" ? canvas : null) },
    getAttribute(name) { return this.attrs[name] ?? null; },
  };
  const copies = [];
  const document = {
    hidden: false,
    getElementById: (id) => (id === "bmc-video" ? frame : null),
    createElement: () => {
      const copy = { width: 0, height: 0, kvmCompleteFrame: false,
        toBlob(resolve) { pending.push(resolve); },
        getContext: () => ({ drawImage() {} }) };
      copies.push(copy);
      return copy;
    },
    dispatchEvent(event) { events.push(event); return true; },
  };
  global.document = document;
  global.CustomEvent = class { constructor(type, init) { this.type = type; this.detail = init?.detail; } };
  global.fetch = async (url, init) => {
    posted.push({ url, init });
    if (state.forbid) return { status: 403, ok: false };
    return { status: 200, ok: true };
  };
  return { posted, pending, events, canvas, frame, document, copies, state };
}

function encode(harness) {
  // Resolve every encode in flight with a blob, in order.
  while (harness.pending.length) harness.pending.shift()({ type: "image/jpeg" });
}

function moveTo(frame, server, src) {
  frame.attrs["data-server"] = server;
  frame.src = src;
}

test("a valid frame reaches only its own server's endpoint", async () => {
  const h = harness();
  const sharing = loadSharing();
  moveTo(h.frame, "x9-lab", "/bmc-console.html?server=x9-lab#3");
  const sent = sharing.share();
  encode(h);
  await sent;
  assert.equal(h.posted.length, 1);
  assert.equal(h.posted[0].url, "/hub/api/console/frame?server=x9-lab");
  assert.equal(h.posted[0].init.method, "POST");
  assert.equal(h.events.length, 1);
  assert.deepEqual(h.events[0].detail, { server: "x9-lab" });
});

test("the default server posts without a server parameter", async () => {
  const h = harness();
  const sharing = loadSharing();
  const sent = sharing.share();
  encode(h);
  await sent;
  assert.equal(h.posted.length, 1);
  assert.equal(h.posted[0].url, "/hub/api/console/frame");
});

test("a frame encoded while the console moved to another server is sent to neither", async () => {
  const h = harness();
  const sharing = loadSharing();
  moveTo(h.frame, "x9-lab", "/bmc-console.html?server=x9-lab#1");
  const sent = sharing.share();
  // The operator switched the console to x10 before the JPEG finished encoding.
  moveTo(h.frame, "x10", "/bmc-console.html?server=x10#2");
  encode(h);
  await sent;
  assert.equal(h.posted.length, 0, "no message may reach either server's endpoint");
});

test("a reload of the same server mid-encode drops the frame being encoded", async () => {
  const h = harness();
  const sharing = loadSharing();
  moveTo(h.frame, "x9-lab", "/bmc-console.html?server=x9-lab#1");
  const sent = sharing.share();
  h.frame.src = "/bmc-console.html?server=x9-lab#2"; // same server, newer load
  encode(h);
  await sent;
  assert.equal(h.posted.length, 0);
});

test("a canvas invalidated mid-encode — sleep, drop or takeover — is never uploaded as fresh", async () => {
  const h = harness();
  const sharing = loadSharing();
  const sent = sharing.share();
  h.canvas.kvmCompleteFrame = false; // the console dropped while this frame was encoding
  encode(h);
  await sent;
  assert.equal(h.posted.length, 0);
});

test("an unmarked, small or hidden console shares nothing at all", async () => {
  const h = harness();
  const sharing = loadSharing();
  h.canvas.kvmCompleteFrame = false;
  await sharing.share();
  assert.equal(h.posted.length, 0);
  h.canvas.kvmCompleteFrame = true;
  h.canvas.width = 32;
  await sharing.share();
  assert.equal(h.posted.length, 0);
  h.canvas.width = 1280;
  h.frame.hidden = true;
  await sharing.share();
  assert.equal(h.posted.length, 0);
  h.frame.hidden = false;
  h.document.hidden = true;
  await sharing.share();
  assert.equal(h.posted.length, 0);
});

test("the close-time copy is sent even though the console is leaving", async () => {
  const h = harness();
  const sharing = loadSharing();
  moveTo(h.frame, "x10", "/bmc-console.html?server=x10#4");
  const sent = sharing.share(true);
  // app.js unloads the frame while the copy encodes: the copy still stands for x10.
  h.frame.src = "about:blank";
  h.frame.attrs["data-server"] = "";
  encode(h);
  await sent;
  assert.equal(h.posted.length, 1);
  assert.equal(h.posted[0].url, "/hub/api/console/frame?server=x10");
  assert.equal(h.copies.length, 1, "the copy, not the live canvas, was encoded");
});

test("a copy whose canvas was invalidated before capture posts nothing", async () => {
  const h = harness();
  const sharing = loadSharing();
  h.canvas.kvmCompleteFrame = false; // dropped before the close began
  const sent = sharing.share(true);
  encode(h);
  await sent;
  assert.equal(h.posted.length, 0);
});

test("a refused viewer stops sharing entirely after the hub's 403", async () => {
  const h = harness();
  const sharing = loadSharing();
  h.state.forbid = true;
  const first = sharing.share();
  encode(h);
  await first;
  assert.equal(h.posted.length, 1);
  h.state.forbid = false;
  const second = sharing.share();
  encode(h);
  await second;
  assert.equal(h.posted.length, 1, "no further frames leave once refused");
});

test("overlapping ticks share one encode instead of racing each other", async () => {
  const h = harness();
  const sharing = loadSharing();
  const first = sharing.share();
  const second = sharing.share(); // still sending: skipped
  encode(h);
  await first;
  await second;
  assert.equal(h.posted.length, 1);
});
