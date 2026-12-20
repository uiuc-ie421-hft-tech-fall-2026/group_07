const test = require("node:test");
const assert = require("node:assert/strict");
const dash = require("../web/dashboard.js");
const servers = require("../web/servers.js");
const { createPoll } = require("../web/poll.js");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const SHA = "f62379110b9fadf78729f3671f3038b0530a157511f159ca5516877313fc9659";
const FLEET = { servers: [
  { name: "x10", state: "attention", power: "on", hottest: { name: "CPU1 Temp", value: 71 },
    attention: ["CPU1 Temp critical", "FAN3 below lower threshold", "PSU2 lost input", "VBAT low"] },
  { name: "x9-lab", state: "ok", power: "off" },
  { name: "@console", state: "ok", power: "on" },
] };

test("states and tones match the Servers page", () => {
  const cases = [{ state: "ok" }, { state: "off" }, { state: "unreachable" }, { state: "unknown" }, { state: "weird" },
    { state: "attention", attention: ["VBAT warning"] }, { state: "attention", attention: ["Fan fault"] },
    { state: "unknown", checking: true }];
  for (const server of cases) {
    assert.equal(dash.dashTone(server), servers.toneFor(server), JSON.stringify(server));
    assert.equal(dash.dashStateLabel(server), servers.stateLabel(server), JSON.stringify(server));
  }
});

test("only bmc-targets.ini servers get tiles, never the IP-KVM console", () => {
  assert.deepEqual(dash.dashServerNames(FLEET, { servers: [{ server: "x9-lab" }, { server: "spare" }, { server: "@console" }] }),
    ["x10", "x9-lab", "spare"]);
  assert.deepEqual(dash.dashServerNames(null, { servers: [{ server: "../x" }, { server: "a b" }] }), []);
  assert.deepEqual(dash.dashServerNames({ servers: [{ name: "@console" }] }, null), []);
});

test("the snapshot line says how old the picture is, where it came from and why it is old", () => {
  const fresh = { server: "x10", has_frame: true, age_s: 20, source: "bmc preview", kept_by: "snapshot", sha256: SHA };
  assert.equal(dash.dashSnapshotLine(fresh), "Taken just now · BMC preview");
  assert.equal(dash.dashSnapshotLine(fresh, 160), "Taken 3 min ago · BMC preview");
  assert.equal(dash.dashSnapshotLine({ ...fresh, age_s: 7200, source: "hub browser console", kept_by: "browser console" }),
    "Taken 2 h ago · browser console");
  assert.equal(dash.dashSnapshotLine({ ...fresh, age_s: 600, kept_by: "screen reading", stored: true,
    error: "another iKVM session holds the console" }),
  "Taken 10 min ago · BMC preview · from the last screen reading · new snapshot failed: another iKVM session holds the console");
  assert.equal(dash.dashSnapshotLine({ server: "x10", has_frame: false }), "No snapshot yet");
  assert.equal(dash.dashSnapshotLine({ server: "x10", has_frame: false, error: "no BMC detected" }), "No snapshot: no BMC detected");
  assert.equal(dash.dashSnapshotLine(null), "Checking for a snapshot…");
  // An X9 makes no preview while its console is open: the newest kept frame, and why.
  const busy = { error: "the BMC did not produce a console preview: this hub's browser BMC console …", error_kind: "busy" };
  assert.equal(dash.dashSnapshotLine({ ...fresh, ...busy, age_s: 90, source: "hub browser console", kept_by: "browser console" }),
    "Taken 2 min ago · browser console · the BMC preview is off while its console is open, so this is the newest frame kept");
  assert.equal(dash.dashSnapshotLine({ server: "x9-lab", has_frame: false, ...busy }),
    "No snapshot: the BMC preview is off while its console is open");
  // No preview at all: the reason is short and power-aware, not the hub's long parenthetical.
  const noPreview = { error: "the BMC made no preview image", error_kind: "no_preview" };
  assert.equal(dash.dashSnapshotLine({ server: "x9-lab", has_frame: false, ...noPreview }, 0, false, "off"),
    "No snapshot: the host is powered off");
  assert.equal(dash.dashSnapshotLine({ server: "x9-lab", has_frame: false, ...noPreview }, 0, false, "on"),
    "No snapshot: no video signal, usually a sleeping display");
  assert.equal(dash.dashSnapshotLine({ server: "x9-lab", has_frame: false, ...noPreview }),
    "No snapshot: no video signal, usually a sleeping display");
  assert.equal(dash.dashSnapshotLine({ ...fresh, ...noPreview, age_s: 18000, stored: true }, 0, false, "on"),
    "Taken 5 h ago · BMC preview · new snapshot failed: no video signal, usually a sleeping display");
  assert.equal(dash.dashSnapshotLine({ ...fresh, ...noPreview, age_s: 18000, stored: true }, 0, false, "off"),
    "Taken 5 h ago · BMC preview · new snapshot failed: the host is powered off");
  // While a new snapshot is asked for.
  assert.equal(dash.dashSnapshotLine(fresh, 0, true), "Taken just now · BMC preview · taking a new one…");
  assert.equal(dash.dashSnapshotLine({ server: "x10", has_frame: false }, 0, true), "Taking a snapshot…");
  assert.equal(dash.dashDue({ next_try_s: 0 }), true);
  assert.equal(dash.dashDue({ has_frame: false }), true);
  assert.equal(dash.dashDue({ next_try_s: 12 }), false);
  assert.equal(dash.dashImageUrl("x10", fresh), "/hub/api/snapshots/x10/image?v=f62379110b9fadf7");
  assert.equal(dash.dashImageUrl("x10", { has_frame: false }), null);
  assert.equal(dash.dashImageUrl("@console", fresh), null);
});

test("a tile model: state, power, hottest, attention, console first", () => {
  const model = dash.dashTileModel("x10", FLEET.servers[0], { has_frame: true, age_s: 900, source: "bmc preview", sha256: SHA });
  assert.equal(model.tone, "fault");
  assert.equal(model.label, "CRITICAL - needs attention");
  assert.equal(dash.dashTileModel("x9-lab", { name: "x9-lab", state: "attention", attention: ["FAN2 is warning"] }, null).label,
    "WARNING - needs attention");
  assert.equal(model.power, "on");
  assert.deepEqual(model.powerIndicator, { state: "on", label: "Power on" });
  assert.deepEqual(dash.dashTileModel("x9-lab", { name: "x9-lab", state: "ok", power: "off" }, null).powerIndicator,
    { state: "off", label: "Power off" });
  assert.deepEqual(dash.dashTileModel("x9-lab", { name: "x9-lab", state: "unreachable" }, null).powerIndicator,
    { state: "unknown", label: "Power unknown" });
  assert.equal(model.hottest, "CPU1 Temp 71 °C");
  assert.deepEqual(model.attention, ["CPU1 Temp critical", "FAN3 below lower threshold", "PSU2 lost input"]);
  assert.equal(model.more, 1);
  assert.equal(model.shotStale, true);
  assert.deepEqual({ ...model.console }, { href: "#console=x10", label: "Open console" });
  assert.equal(model.details.href, "/servers.html#server-x10");
  const unreachable = dash.dashTileModel("x9-lab", { name: "x9-lab", state: "unreachable", error: "BMC did not answer" }, null);
  assert.deepEqual(unreachable.attention, ["BMC did not answer"]);
  assert.equal(unreachable.image, null);
  assert.equal(dash.dashTileModel("new", undefined, undefined).label, "Not checked yet");
  assert.equal(dash.dashCountsLine([model, unreachable, dash.dashTileModel("x", { state: "ok" })]), "3 servers · 2 with a fault");
  assert.equal(dash.dashCountsLine([]), "No servers configured");
});

// --- the page, with a fake hub and the real poll.js timing -----------------------------------------

function page({ hidden = false } = {}) {
  const nodes = { dashboard: element("section"), "dashboard-grid": element("div"), "dashboard-count": element("strong"),
    "dashboard-note": element("p"), "rack-view": element("main") };
  const doc = documentDouble(nodes);
  doc.hidden = hidden;
  const timers = [];
  const requests = [];
  const answers = {
    "/hub/api/snapshots": { servers: [
      { server: "x10", has_frame: true, age_s: 300, source: "bmc preview", kept_by: "screen reading", stored: true, sha256: SHA },
      { server: "x9-lab", has_frame: false, next_try_s: 0 }], min_interval_s: 60 },
    "/hub/api/snapshots/x10": { server: "x10", has_frame: true, age_s: 0, source: "bmc preview", kept_by: "snapshot",
      stored: false, sha256: SHA.replace("f6", "a1") },
    "/hub/api/snapshots/x9-lab": { server: "x9-lab", has_frame: false, error: "another iKVM session holds the console" },
  };
  // An answer may be a function: its promise, so a test can hold a request open.
  const fetch = async (path) => {
    requests.push(path);
    const body = typeof answers[path] === "function" ? await answers[path]() : answers[path];
    return { ok: !!body, status: body ? 200 : 404, json: async () => body };
  };
  let clock = 1_000_000;
  let ids = 0;
  const poll = createPoll({ document: doc, window: null, fetch, now: () => clock,
    setTimeout: (fn, ms) => { timers.push({ id: ++ids, fn, at: clock + ms }); return ids; },
    clearTimeout: (id) => { const at = timers.findIndex((timer) => timer.id === id); if (at >= 0) timers.splice(at, 1); } });
  const board = dash.createDashboard({ document: doc, fetch, poll, now: () => clock });
  // Runs the timers that are due by the fake clock, and what they start (or an event started).
  async function runTimers() {
    for (;;) {
      for (let i = 0; i < 20; i++) await settle();
      const due = timers.filter((timer) => timer.at <= clock).sort((a, b) => a.at - b.at)[0];
      if (!due) return;
      timers.splice(timers.indexOf(due), 1);
      due.fn();
      for (let i = 0; i < 20; i++) await settle();
    }
  }
  return { doc, nodes, board, requests, runTimers, answers, advance(ms) { clock += ms; } };
}

const tiles = (nodes) => nodes["dashboard-grid"].children;
const find = (node, predicate) => predicate(node) ? node : node.children.map((child) => find(child, predicate)).find(Boolean);

test("one tile per server with its snapshot, state and console link; no IP-KVM console", async () => {
  const { doc, nodes, board, requests, runTimers } = page();
  board.start();
  await doc.dispatchEvent({ type: "console:status", detail: { fleet: FLEET } });
  await runTimers();
  assert.deepEqual(requests, ["/hub/api/snapshots", "/hub/api/snapshots/x10", "/hub/api/snapshots/x9-lab"]);
  assert.deepEqual(tiles(nodes).map((tile) => tile.attributes["data-server"]), ["x10", "x9-lab"]);
  const all = tiles(nodes).map(text).join("\n");
  assert.doesNotMatch(all + text(nodes["dashboard-count"]), /IP-KVM|@console/);
  assert.equal(text(nodes["dashboard-count"]), "2 servers · 1 with a fault");
  const [x10, x9] = tiles(nodes);
  assert.equal(x10.attributes["data-tone"], "fault");
  assert.match(text(x10), /Taken just now · BMC preview/);
  // Power is the dot, not facts-line text; the facts keep the hottest sensor only.
  assert.match(text(x10), /Hottest CPU1 Temp 71 °C/);
  assert.doesNotMatch(text(x10), /Power/);
  const x10Dot = find(x10, (node) => node.className === "dash-dot");
  assert.equal(x10Dot.attributes["data-power"], "on");
  assert.equal(x10Dot.attributes["aria-label"], "Power on");
  assert.equal(find(x10, (node) => node.className === "dash-dot-note"), undefined);
  assert.match(text(x10), /CRITICAL - needs attention/);
  assert.match(text(x10), /CPU1 Temp critical/);
  assert.match(text(x10), /and 1 more/);
  const img = find(x10, (node) => node.tag === "img");
  assert.equal(img.src, "/hub/api/snapshots/x10/image?v=a12379110b9fadf7");
  const shot = find(x10, (node) => node.className.startsWith("dash-shot") && node.tag === "a");
  assert.equal(shot.href, "/servers.html#server-x10");
  assert.equal(shot.attributes["aria-label"], "Details for x10");
  const primary = find(x10, (node) => node.className === "btn btn-primary");
  assert.deepEqual([primary.href, primary.textContent], ["#console=x10", "Open console"]);
  assert.equal(find(x10, (node) => node.textContent === "Details"), undefined);
  // No frame: a placeholder, and why.
  assert.equal(find(x9, (node) => node.tag === "img"), undefined);
  assert.match(text(x9), /No snapshot \| No snapshot: another iKVM session holds the console/);
  assert.match(text(x9), /x9-lab \| Healthy/);
  assert.doesNotMatch(text(x9), /Power/);
  assert.equal(find(x9, (node) => node.className === "dash-dot").attributes["data-power"], "off");
  assert.equal(nodes["dashboard-note"].hidden, true);
});

test("a stored frame is shown with its age before a new one arrives", async () => {
  const { nodes, board, answers, runTimers } = page();
  delete answers["/hub/api/snapshots/x10"];  // the per-server call fails; the listing's frame stays
  board.start();
  await runTimers();
  const [x10] = tiles(nodes);
  assert.match(text(x10), /Taken 5 min ago · BMC preview · from the last screen reading/);
  assert.equal(find(x10, (node) => node.tag === "img").src, `/hub/api/snapshots/x10/image?v=${SHA.slice(0, 16)}`);
  assert.match(text(x10), /Not checked yet/);  // no fleet state yet
  // With nothing reported, the dot is the unknown-power amber and the note says why.
  const dot = find(x10, (node) => node.className === "dash-dot");
  assert.equal(dot.attributes["data-power"], "unknown");
  assert.equal(dot.attributes["aria-label"], "Power unknown");
  assert.equal(find(x10, (node) => node.className === "dash-dot-note").textContent, "Power unknown");
});

test("nothing is fetched while the page is hidden or the dashboard is not shown", async () => {
  const { doc, nodes, board, requests, runTimers, advance } = page({ hidden: true });
  board.start();
  await runTimers();
  assert.deepEqual(requests, []);
  // Visible again: it runs at once.
  doc.hidden = false;
  await doc.dispatchEvent({ type: "visibilitychange" });
  await runTimers();
  assert.equal(requests.length, 3);
  // Another view (the 2D rack) is shown: the next round does not ask.
  nodes.dashboard.hidden = true;
  advance(dash.DASH_REFRESH_MS);
  await doc.dispatchEvent({ type: "rack:home-mode", detail: { mode: "2d" } });
  await runTimers();
  assert.equal(requests.length, 3);
  // Back on the dashboard after a minute: one more round.
  nodes.dashboard.hidden = false;
  await doc.dispatchEvent({ type: "rack:home-mode", detail: { mode: "dashboard" } });
  await runTimers();
  assert.deepEqual(requests.slice(3), ["/hub/api/snapshots", "/hub/api/snapshots/x10", "/hub/api/snapshots/x9-lab"]);
  // The tab is hidden: the loop stops without asking again.
  doc.hidden = true;
  advance(dash.DASH_REFRESH_MS);
  await doc.dispatchEvent({ type: "visibilitychange" });
  await runTimers();
  assert.equal(requests.length, 6);
});

test("coming back to the dashboard asks at once for every server that is due, and reuses a fresh snapshot", async () => {
  const { doc, nodes, board, requests, answers, runTimers, advance } = page();
  // The hub snapped x10 20 s ago: within its minute, so only x9-lab is asked for.
  answers["/hub/api/snapshots"].servers[0].next_try_s = 40;
  board.start();
  await runTimers();
  assert.deepEqual(requests, ["/hub/api/snapshots", "/hub/api/snapshots/x9-lab"]);
  // Off to a console for ten seconds, where the console shared a frame of x10 ...
  nodes["rack-view"].hidden = true;
  await doc.dispatchEvent({ type: "rack:view", detail: { view: "console" } });
  advance(10000);
  answers["/hub/api/snapshots"].servers[0] = { server: "x10", has_frame: true, age_s: 2, source: "hub browser console",
    kept_by: "browser console", stored: true, sha256: SHA.replace("f6", "c3"), next_try_s: 30 };
  // ... and back: the list comes at once, without waiting for the minute, and shows that frame.
  nodes["rack-view"].hidden = false;
  await doc.dispatchEvent({ type: "rack:view", detail: { view: "dashboard" } });
  await runTimers();
  assert.deepEqual(requests.slice(2), ["/hub/api/snapshots", "/hub/api/snapshots/x9-lab"]);
  const [x10] = tiles(nodes);
  assert.match(text(x10), /Taken just now · browser console/);
  assert.equal(find(x10, (node) => node.tag === "img").src, "/hub/api/snapshots/x10/image?v=c32379110b9fadf7");
  // A frame the closing console shares after that list makes the dashboard list again.
  await doc.dispatchEvent({ type: "console:frame-shared", detail: { server: "x10" } });
  await runTimers();
  assert.deepEqual(requests.slice(4), ["/hub/api/snapshots"]);
});

test("each tile shows that its snapshot is being taken, then the picture", async () => {
  const { nodes, board, answers, runTimers } = page();
  let release;
  const meta = answers["/hub/api/snapshots/x9-lab"];
  answers["/hub/api/snapshots/x9-lab"] = () => new Promise((resolve) => { release = () => resolve(
    { server: "x9-lab", has_frame: true, age_s: 0, source: "bmc preview", kept_by: "snapshot", sha256: SHA }); });
  board.start();
  await runTimers();
  let [, x9] = tiles(nodes);
  assert.match(text(x9), /Taking a snapshot…/);
  assert.equal(find(x9, (node) => node.tag === "a").className, "dash-shot loading");
  release();
  await runTimers();
  [, x9] = tiles(nodes);
  assert.match(text(x9), /Taken just now · BMC preview/);
  assert.doesNotMatch(text(x9), /Taking/);
  assert.equal(find(x9, (node) => node.tag === "img").src, `/hub/api/snapshots/x9-lab/image?v=${SHA.slice(0, 16)}`);
  assert.ok(meta);
});

test("with no servers configured the dashboard says so", async () => {
  const { doc, nodes, board, answers, runTimers } = page();
  answers["/hub/api/snapshots"] = { servers: [], min_interval_s: 60 };
  board.start();
  await doc.dispatchEvent({ type: "console:status", detail: { fleet: { servers: [{ name: "@console", state: "ok" }] } } });
  await runTimers();
  assert.equal(tiles(nodes).length, 0);
  assert.equal(nodes["dashboard-note"].hidden, false);
  assert.match(nodes["dashboard-note"].textContent, /No servers configured/);
});
