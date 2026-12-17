// The Servers page focused on one server (#server-<name>): the summary card and the daily routine
// check card show that server only; with no focus, or an unknown name, they show the whole fleet.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { focusFrom, mentions, focusedSummary } = require("../web/servers.js");
const { serverHeadline, forServer, findingLine } = require("../web/routine.js");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const SUMMARY = {
  status: "ok", epoch: 1, model: "m", headline: "Neither server is clear; x10's VBAT alarm needs attention first.",
  servers: { x10: "On; VBAT is non-recoverable, and its event log is full", "x9-lab": "On; one fan warning" },
  next: ["Replace x10's CMOS battery.", "Check FAN2 on x9-lab.", "Clear x10 and x9-lab event logs after archiving."],
  other: [],
};

test("a #server- hash focuses only on a configured server", () => {
  const names = ["x10", "x9-lab", "rack 2"];
  assert.equal(focusFrom("#server-x10", names), "x10");
  assert.equal(focusFrom("#server-rack%202", names), "rack 2");
  assert.equal(focusFrom("#server-nope", names), null);
  assert.equal(focusFrom("#server-", names), null);
  assert.equal(focusFrom("", names), null);
  assert.equal(focusFrom("#server-%E0%A4%A", names), null);  // a malformed escape is not a crash
});

test("steps are matched to a server by its whole name", () => {
  assert.equal(mentions("Replace x10's CMOS battery.", "x10"), true);
  assert.equal(mentions("X10: check the fans", "x10"), true);
  assert.equal(mentions("Check FAN2 on x9-lab.", "x9"), false);
  assert.equal(mentions("Look at x100 first", "x10"), false);
  assert.equal(mentions("Check FAN2 on x9-lab.", "x9-lab"), true);
  assert.equal(mentions("a.b is fine", "a.b"), true);
  assert.equal(mentions("aXb is fine", "a.b"), false);  // the name is not a pattern
});

test("the focused summary is the server's own line and the steps that name it", () => {
  const part = focusedSummary(SUMMARY, "x10", ["x10", "x9-lab"]);
  assert.equal(part.note, SUMMARY.servers.x10);
  assert.deepEqual(part.next, ["Replace x10's CMOS battery.", "Clear x10 and x9-lab event logs after archiving."]);
  assert.equal(part.skipped, 1);
  assert.deepEqual(focusedSummary(SUMMARY, "x9-lab", ["x10", "x9-lab"]).next,
    ["Check FAN2 on x9-lab.", "Clear x10 and x9-lab event logs after archiving."]);
  // A step that names no server is about every server; one that names only other servers is left out.
  const general = { next: ["Archive both servers' event logs.", "Check FAN2 on x9-lab."], other: ["Firmware is current."] };
  assert.deepEqual(focusedSummary(general, "x10", ["x10", "x9-lab"]),
    { note: "", next: ["Archive both servers' event logs."], other: ["Firmware is current."], skipped: 1 });
  // One server: every step is about it, named or not.
  assert.deepEqual(focusedSummary({ next: ["Replace the battery."] }, "x10", ["x10"]).next, ["Replace the battery."]);
  assert.deepEqual(focusedSummary(null, "x10", ["x10"]), { note: "", next: [], other: [], skipped: 0 });
});

const ROUTINE = {
  role: "operator", enabled: true, schedule: "daily", running: null,
  last_run: { finished: "2026-12-17T06:15:42Z", trigger: "timer", duration_s: 8, report: "2026-12-17T061533Z.json",
    summary: { servers: 2, findings: 3, new: 2, cleared: 0 } },
  findings: [
    { id: "x10:attention:vbat", server: "x10", severity: "fault", text: "x10: VBAT is non-recoverable", new: true },
    { id: "x10:sel-full", server: "x10", severity: "warn", text: "x10: its BMC event log is 100% full" },
    { id: "x9-lab:attention:fan2", server: "x9-lab", severity: "warn", text: "x9-lab: FAN2 is warning", new: true },
  ],
  cleared: [{ id: "x9-lab:power-off", server: "x9-lab", text: "x9-lab is powered off" }],
  sessions: [{ state: "awaiting_approval", server: "x10", conversation: "abc123def456",
    proposal: { title: "Clear the BMC event log of x10" } },
  { state: "declined", server: "x9-lab", proposal: { title: "Clear the BMC event log of x9-lab" } }],
  candidates: [],
};

test("the routine card's counts and lines for one server", () => {
  assert.equal(serverHeadline(ROUTINE, "x10"), "2 findings, 1 new on x10.");
  assert.equal(serverHeadline(ROUTINE, "x9-lab"), "1 finding, 1 new, 1 cleared since the check before on x9-lab.");
  assert.equal(serverHeadline({ ...ROUTINE, findings: [], cleared: [] }, "x10"), "No findings on x10 at the last check.");
  assert.match(serverHeadline({ last_run: null, enabled: true }, "x10"), /^No check has run yet/);
  assert.equal(forServer(ROUTINE.findings, "x10").length, 2);
  assert.equal(forServer(ROUTINE.findings, null).length, 3);
  assert.equal(findingLine(ROUTINE.findings[0], "x10"), "New: VBAT is non-recoverable");
  assert.equal(findingLine(ROUTINE.findings[0]), "New: x10: VBAT is non-recoverable");
});

// The page with both scripts in one window, as servers.html loads them.
async function openPage(hash, summary) {
  const html = fs.readFileSync(path.join(__dirname, "../web/servers.html"), "utf8");
  const nodes = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m => [m[1], element()]));
  nodes["summary-title"].textContent = "Fleet summary";
  const document = documentDouble(nodes, { body: { dataset: { page: "servers" } },
    createTextNode: (value) => ({ textContent: value, children: [] }) });
  const location = { hash, search: "", pathname: "/servers.html" };
  const pushed = [];
  const events = {};
  const fleet = { total: 2, counts: { attention: 2 }, poll_seconds: 120, agent: { provider: "anthropic" },
    servers: [{ name: "x10", state: "attention", attention: ["VBAT is non-recoverable"] },
      { name: "x9-lab", state: "attention", attention: ["FAN2 is warning"] }],
    summary: summary || { ...SUMMARY, servers: { ...SUMMARY.servers, x10: "<b>On</b>; VBAT is non-recoverable" } } };
  const context = vm.createContext({
    document, location, URLSearchParams, CustomEvent: CustomEventDouble, setTimeout() {}, clearTimeout() {},
    history: { pushState(state, title, url) { pushed.push(url); location.hash = ""; } },
    fetch: async (url) => ({ ok: true, status: 200, json: async () => (url === "/hub/api/routine" ? ROUTINE : fleet) }),
    addEventListener(type, callback) { events[type] = callback; },
  });
  for (const name of ["servers.js", "routine.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), context);
  }
  await document.ready();
  await settle();
  assert.equal(nodes["fleet-error"].textContent, "", "the page rendered without an error");
  return { nodes, document, location, events, pushed };
}

function expectFleetWide(nodes) {
  assert.equal(nodes["summary-title"].textContent, "Fleet summary");
  assert.equal(nodes["summary-headline"].textContent, SUMMARY.headline);
  assert.equal(nodes["summary-next"].children.length, 3);
  assert.equal(nodes["summary-rewrite"].textContent, "Rewrite summary");
  assert.equal(nodes["summary-ask"].hidden, true);
  assert.equal(nodes["routine-title"].textContent, "Daily routine check");
  assert.equal(nodes["routine-headline"].textContent, "3 findings, 2 new on 2 servers.");
  assert.equal(nodes["routine-findings"].children.length, 3);
  assert.equal(nodes["routine-sessions"].children.length, 2);
  assert.equal(nodes["routine-run"].textContent, "Run the check now");
  assert.equal(nodes["routine-report"].textContent, "Latest report");
  assert.equal(nodes["selected-server"].hidden, true);
}

function expectX10(nodes) {
  assert.equal(nodes["summary-title"].textContent, "Agent summary · x10");
  // Model text goes in as text: the markup is shown, not parsed.
  assert.equal(nodes["summary-headline"].textContent, "<b>On</b>; VBAT is non-recoverable");
  assert.deepEqual(nodes["summary-next"].children.map(item => item.textContent),
    ["Replace x10's CMOS battery.", "Clear x10 and x9-lab event logs after archiving."]);
  assert.match(nodes["summary-meta"].textContent, /from the fleet summary; 1 step is about other servers/);
  assert.equal(nodes["summary-rewrite"].textContent, "Rewrite fleet summary");
  assert.equal(nodes["summary-ask"].hidden, false);
  assert.match(new URLSearchParams(nodes["summary-ask"].href.split("?")[1]).get("ask"), /^Summarize x10 /);
  assert.equal(nodes["routine-title"].textContent, "Daily routine check · x10");
  assert.equal(nodes["routine-headline"].textContent, "2 findings, 1 new on x10.");
  assert.deepEqual(nodes["routine-findings"].children.map(item => item.textContent),
    ["New: VBAT is non-recoverable", "its BMC event log is 100% full"]);
  assert.match(text(nodes["routine-sessions"]), /event log of x10/);
  assert.doesNotMatch(text(nodes["routine-sessions"]), /x9-lab/);
  assert.equal(nodes["routine-card"].dataset.state, "findings");
  assert.equal(nodes["routine-run"].textContent, "Run the check now (all servers)");
  assert.equal(nodes["routine-report"].textContent, "Latest report (all servers)");
  assert.equal(nodes["selected-server"].hidden, false);
}

test("with no focus the summary and routine cards cover the whole fleet", async () => {
  const { nodes } = await openPage("");
  expectFleetWide(nodes);
});

test("focused on x10, the summary and routine cards show x10 only, and follow the hash", async () => {
  const { nodes, document, location, events, pushed } = await openPage("#server-x10");
  expectX10(nodes);
  assert.deepEqual(document.events.filter(e => e.type === "servers:focus").map(e => e.detail.server), ["x10"]);

  location.hash = "#server-x9-lab";
  events.hashchange();
  assert.equal(nodes["summary-title"].textContent, "Agent summary · x9-lab");
  assert.equal(nodes["summary-headline"].textContent, "On; one fan warning");
  assert.equal(nodes["routine-headline"].textContent, "1 finding, 1 new, 1 cleared since the check before on x9-lab.");
  assert.deepEqual(nodes["routine-findings"].children.map(item => item.textContent), ["New: FAN2 is warning"]);

  location.hash = "#server-nope";  // not a configured server: the whole fleet
  events.hashchange();
  expectFleetWide(nodes);

  location.hash = "#server-x10";
  events.hashchange();
  expectX10(nodes);
  // Ctrl-click opens the link in a new tab: this page keeps its focus.
  nodes["show-all-servers"].listeners.click({ ctrlKey: true, preventDefault() { throw new Error("prevented"); } });
  assert.deepEqual(pushed, []);
  nodes["show-all-servers"].listeners.click({ button: 0, preventDefault() {} });
  assert.deepEqual(pushed, ["/servers.html"]);
  expectFleetWide(nodes);
  assert.deepEqual(document.events.filter(e => e.type === "servers:focus").map(e => e.detail.server),
    ["x10", "x9-lab", null, "x10", null]);
});

test("a server the summary has no line for says so rather than showing the fleet's headline", async () => {
  const { nodes } = await openPage("#server-x10", { ...SUMMARY, servers: { "x9-lab": "On; one fan warning" } });
  assert.equal(nodes["summary-title"].textContent, "Agent summary · x10");
  assert.equal(nodes["summary-headline"].textContent, "The last summary had no line for x10.");
  assert.equal(nodes["summary-next"].children.length, 2);
});
