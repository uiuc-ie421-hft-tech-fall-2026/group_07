const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

test("rack shortcuts include only servers needing attention", () => {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  const context = vm.createContext({ document: { addEventListener() {} } });
  vm.runInContext(source, context);
  const fleet = {servers: [{name: "x9", state: "attention"}, {name: "x10", state: "unreachable"}]};
  assert.deepEqual(Array.from(context.rackAlertEntries(fleet, "x10"), row => row.name), ["x10", "x9"]);
  assert.equal(fleet.servers[0].name, "x9");
  const entries = context.rackAlertEntries({ servers: [
    { name: "healthy", state: "ok" },
    { name: "x9-lab", state: "attention", attention: ["VBAT warning"] },
    { name: "offline", state: "unreachable" },
    { name: "critical", state: "attention", attention: ["Fan fault"] },
  ] });
  assert.deepEqual(Array.from(entries, ({ name, tone, label }) => ({ name, tone, label })), [
    { name: "x9-lab", tone: "warn", label: "Warning" },
    { name: "offline", tone: "fault", label: "Unreachable" },
    { name: "critical", tone: "fault", label: "Error" },
  ]);
});

const rack = require("../web/rack.js");

test("U ranges map to pixels top-down, and back", () => {
  assert.deepEqual(rack.rackItemBox(42, { bottom: 1, height: 1 }, 16), { top: 41 * 16, height: 16 });
  assert.deepEqual(rack.rackItemBox(42, { bottom: 41, height: 2 }, 16), { top: 0, height: 32 });
  assert.deepEqual(rack.rackItemBox(12, { bottom: 3, height: 4 }, 10), { top: 60, height: 40 });
  assert.equal(rack.rackUnitAt(42, 0, 16), 42);
  assert.equal(rack.rackUnitAt(42, 41 * 16 + 5, 16), 1);
  assert.equal(rack.rackUnitAt(42, 9999, 16), 1);
  assert.equal(rack.rackUnitAt(42, -50, 16), 42);
  assert.equal(rack.rackUnitScale(42, 672), 16);
  assert.equal(rack.rackUnitScale(60, 300), 10);   // never below 10 px per U
  assert.equal(rack.rackUnitScale(12, 900), 22);   // nor above 22
});

test("ranges are checked against the rack's bounds and other items", () => {
  const r = { height: 12, items: [{ key: "a", server: "x9-lab", bottom: 5, height: 2 }] };
  assert.equal(rack.rackRangeProblem(r, 1, 4), null);
  assert.equal(rack.rackRangeProblem(r, 7, 6), null);          // top U is usable
  assert.match(rack.rackRangeProblem(r, 8, 6), /does not fit a 12U rack/);
  assert.match(rack.rackRangeProblem(r, 0, 1), /bottom U/);
  assert.match(rack.rackRangeProblem(r, 4, 2), /Overlaps x9-lab at U5/);
  assert.match(rack.rackRangeProblem(r, 6, 1), /Overlaps x9-lab at U6/);
  assert.equal(rack.rackRangeProblem(r, 6, 1, "a"), null);    // moving itself
  assert.match(rack.rackRangeProblem(r, 1, 0), /Height must be/);
  assert.match(rack.rackRangeProblem(r, 1, 1.5), /Height must be/);
  assert.equal(rack.rackFreeBottom(r, 4), 1);
  assert.equal(rack.rackFreeBottom(r, 5), 7);
  assert.equal(rack.rackFreeBottom(r, 7), null);
});

test("whole-layout problems match the hub's rules", () => {
  const problems = rack.rackProblems({ racks: [
    { key: "r1", name: "A", height: 12, items: [
      { key: "i1", server: "x9-lab", bottom: 1, height: 2, console: true },
      { key: "i2", kind: "pdu", label: "PDU", bottom: 2, height: 1 },
      { key: "i3", server: "@console", bottom: 11, height: 3 }] },
    { key: "r2", name: " ", height: 70, items: [{ key: "i4", server: "x9-lab", bottom: 1, height: 1 }] }] });
  const text = problems.map((p) => p.message).join("\n");
  assert.match(text, /PDU: Overlaps x9-lab at U2/);
  assert.match(text, /IP-KVM console: U11–U13 does not fit a 12U rack/);
  assert.match(text, /A rack needs a name/);
  assert.match(text, /height must be 1–60 U/);
  assert.match(text, /x9-lab is placed twice/);
  assert.match(text, /Only one server can be the IP-KVM console/);
  assert.deepEqual(problems.filter((p) => p.item).map((p) => p.item).sort(), ["i2", "i3", "i4"]);
  assert.deepEqual(rack.rackProblems({ racks: [{ key: "r", name: "A", height: 42, items: [] }] }), []);
});

test("unplaced, missing and counts come from the hub's server list", () => {
  const view = { servers: ["x9-lab", "x10-db"], racks: [
    { id: "rack-1", name: "A", height: 42, items: [{ server: "x9-lab", bottom: 1, height: 2 },
      { server: "old-name", bottom: 5, height: 1 }, { kind: "switch", label: "ToR", bottom: 42, height: 1 }] }] };
  assert.deepEqual(rack.rackUnplaced(view.servers, view), ["x10-db"]);
  assert.deepEqual(rack.rackMissing(view.servers, view), ["old-name"]);
  assert.deepEqual(rack.rackCounts(view), { racks: 1, placed: 2, unplaced: 1, missing: 1, units: 42, used: 4 });
  assert.equal(rack.rackLegendText(view), "1 rack · 2 placed · 1 unplaced · 1 missing · 4/42 U used");
  assert.equal(rack.rackLegendText({ servers: ["a"], racks: [] }), "No rack layout yet · 1 server");
  assert.equal(rack.rackLegendText(null), "Rack layout unavailable");
});

test("the IP-KVM console is never counted as a server", () => {
  // An older hub listed "@console" among the servers; with x10 and x9-lab that read as three.
  for (const servers of [["x10", "x9-lab"], ["x10", "x9-lab", "@console"]]) {
    const empty = { servers, racks: [] };
    assert.equal(rack.rackLegendText(empty), "No rack layout yet · 2 servers");
    assert.deepEqual(rack.rackUnplaced(servers, empty), ["x10", "x9-lab"]);
    assert.equal(rack.rackConsoleMachine(empty), null);
    // Both machines placed, x10 marked as the console's: nothing is left unplaced.
    const assigned = { servers, racks: [{ id: "rack-1", name: "A", height: 42, items: [
      { server: "x10", bottom: 1, height: 2, console: true }, { server: "x9-lab", bottom: 3, height: 2 }] }] };
    assert.deepEqual(rack.rackUnplaced(servers, assigned), []);
    assert.deepEqual(rack.rackMissing(servers, assigned), []);
    assert.equal(rack.rackLegendText(assigned), "1 rack · 2 placed · 4/42 U used");
    assert.equal(rack.rackConsoleMachine(assigned), "x10");
    // A layout saved with the @console entry keeps working: placed, but not a server and not missing.
    const legacy = { servers, racks: [{ id: "rack-1", name: "A", height: 42, items: [
      { server: "@console", bottom: 1, height: 2 }, { server: "x9-lab", bottom: 3, height: 2 }] }] };
    assert.deepEqual(rack.rackUnplaced(servers, legacy), ["x10"]);
    assert.deepEqual(rack.rackMissing(servers, legacy), []);
    assert.equal(rack.rackLegendText(legacy), "1 rack · 1 placed · 1 unplaced · 4/42 U used");
    assert.equal(rack.rackConsoleMachine(legacy), "@console");
    assert.equal(rack.rackOpenTarget(legacy.racks[0].items[0]).kind, "console");
  }
});

test("opening the console names the server it shows", () => {
  assert.deepEqual({ ...rack.rackOpenTarget({ server: "x10", console: true }) },
    { kind: "console", server: "x10", href: "#console=x10", label: "Open console" });
  assert.deepEqual({ ...rack.rackOpenTarget({ server: "@console" }) },
    { kind: "console", server: null, href: "#console", label: "Open console" });
  assert.deepEqual({ ...rack.rackHashView("#console=x9-lab") }, { view: "console", server: "x9-lab" });
  assert.deepEqual({ ...rack.rackHashView("#console") }, { view: "console", server: null });
  assert.deepEqual({ ...rack.rackHashView("#rack") }, { view: "rack", server: null });
  assert.deepEqual({ ...rack.rackHashView("") }, { view: "rack", server: null });
  // A name that is not a bmc-targets.ini name is dropped, not passed on.
  for (const hash of ["#console=..%2Fx10", "#console=%E0%A4%A", "#console=a%20b", "#console=" + "a".repeat(65)]) {
    assert.deepEqual({ ...rack.rackHashView(hash) }, { view: "console", server: null }, hash);
  }
  assert.equal(rack.rackConsoleHash("x 10"), "#console");
});

test("opening a server goes to the console or to its Servers card", () => {
  assert.equal(rack.rackOpenTarget({ server: "@console" }).kind, "console");
  assert.equal(rack.rackOpenTarget({ server: "x9-lab", console: true }).kind, "console");
  assert.equal(rack.rackOpenTarget({ server: "x 10" }).href, "/servers.html#server-x%2010");
  assert.equal(rack.rackOpenTarget({ kind: "pdu" }), null);
  // With no layout the 3D aisle is empty racks: the IP-KVM console is not drawn as a server.
  const fallback = rack.rackFallbackLayout();
  assert.equal(fallback.racks.length, 8);
  assert.deepEqual(fallback.racks.flatMap((r) => r.items), []);
});

test("the home page opens on the dashboard; 2D and 3D are choices", () => {
  assert.equal(rack.rackHomeMode(undefined, false), "dashboard");
  assert.equal(rack.rackHomeMode("dashboard", false), "dashboard");
  assert.equal(rack.rackHomeMode("2d", false), "2d");
  assert.equal(rack.rackHomeMode("3d", false), "3d");
  assert.equal(rack.rackHomeMode("3d", true), "dashboard");   // performance mode: no 3D
  assert.equal(rack.rackHomeMode("2d", true), "2d");
  assert.equal(rack.rackHomeMode("4d", false), "dashboard");
  // The page itself: the dashboard is the first mode button and pressed, the 2D rack is not.
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  assert.match(html, /<button id="rack-mode-dash" type="button" aria-pressed="true">\[ DASHBOARD \]<\/button>\s*<button id="rack-mode-2d" type="button" aria-pressed="false">/);
  assert.match(html, /<section id="dashboard" class="dash"/);
  assert.match(html, /<script src="dashboard\.js\?v=[a-z0-9]+" defer><\/script>/);
});

test("the layout editor no longer offers the IP-KVM console as an item to place", () => {
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  assert.doesNotMatch(source, /label: "Connection"/);
  assert.doesNotMatch(source, /value: `server:\$\{RACK_CONSOLE_ID\}`/);
});

test("the editor's draft places, moves and removes, and sends a clean layout", () => {
  const draft = rack.createRackDraft({ version: 3, racks: [
    { id: "rack-1", name: "A", height: 12, items: [{ server: "x9-lab", bottom: 1, height: 2 }] }] });
  assert.equal(draft.dirty(), false);
  const [a] = draft.racks;
  assert.match(draft.place(a.key, { server: "x9-lab", bottom: 5, height: 1 }).error, /already in a rack/);
  assert.match(draft.place(a.key, { server: "x10-db", bottom: 2, height: 2 }).error, /Overlaps x9-lab/);
  const placed = draft.place(a.key, { server: "x10-db", bottom: 3, height: 2, console: true });
  assert.equal(placed.item.console, true);
  assert.match(draft.place(a.key, { kind: "toaster", bottom: 8, height: 1 }).error, /Pick a server/);
  const pdu = draft.place(a.key, { kind: "pdu", label: "  PDU A ", bottom: 12, height: 1 }).item;
  const b = draft.addRack("B", 24);
  assert.match(draft.move(placed.item.key, { rack: b.key, bottom: 24, height: 2 }).error, /does not fit a 24U rack/);
  assert.equal(draft.move(placed.item.key, { rack: b.key, bottom: 10, height: 4, console: false }).item.console, undefined);
  assert.deepEqual(a.items.map((i) => i.server || i.kind), ["x9-lab", "pdu"]);
  assert.equal(b.items[0].server, "x10-db");
  draft.updateRack(a.key, { height: 10 });     // the PDU at U12 no longer fits
  assert.equal(draft.problems().length, 1);
  assert.equal(draft.problems()[0].item, pdu.key);
  draft.remove(pdu.key);
  assert.deepEqual(draft.problems(), []);
  assert.equal(draft.dirty(), true);
  assert.deepEqual(draft.payload(3), { version: 3, racks: [
    { id: "rack-1", name: "A", height: 10, items: [{ server: "x9-lab", bottom: 1, height: 2 }] },
    { name: "B", height: 24, items: [{ server: "x10-db", bottom: 10, height: 4 }] }] });
  assert.equal(draft.removeRack(b.key), true);
  assert.equal(draft.racks.length, 1);
  for (let n = 0; n < 15; n++) draft.addRack();
  assert.equal(draft.addRack(), null);           // at most 16 racks
});

test("the page keeps the console-machine function it publishes an object under", () => {
  // window.rackConsoleMachine = {...} replaces the global function of that name in a plain script,
  // so the page must not call it by that name after the first announcement.
  const source = fs.readFileSync(path.join(__dirname, "../web/rack.js"), "utf8");
  const page = source.slice(source.indexOf("// --- the page"));
  assert.match(page, /window\.rackConsoleMachine = /);
  assert.doesNotMatch(page, /[^.\w]rackConsoleMachine\(/);
});
