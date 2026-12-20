// The Servers page focused on one server (#server-<name>): the summary card and the daily routine
// check card show that server only; with no focus, or an unknown name, they show the whole fleet.
// Also the page's layout: the order of its sections, selecting another server from its card, long
// list items cut to two lines, and buttons that keep one width when their label changes.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { focusFrom, routineScrollRequested, mentions, focusedSummary, selectsCard, bmcPowerAvailability, powerUnavailableReason,
  memtestAvailability, memtestUnavailableReason } = require("../web/servers.js");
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
  assert.equal(routineScrollRequested("?routine=1&filter=attention"), true);
  assert.equal(routineScrollRequested("?filter=attention"), false);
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

const HTML = fs.readFileSync(path.join(__dirname, "../web/servers.html"), "utf8");
// The sections of <main>, in the page's own order (the order with no focus).
const SECTIONS = ["selected-server", "fleet-head", "fleet-error", "summary-pair", "vmedia-card", "screen-card", "fleet-empty",
  "server-grid"];

test("the page's sections are in the order the scripts expect", () => {
  const at = SECTIONS.map((id) => HTML.indexOf('id="' + id + '"'));
  assert.ok(at.every((index) => index > HTML.indexOf('<main id="servers-main"')), "every section is inside <main>");
  assert.deepEqual(at, [...at].sort((a, b) => a - b));
  // The summary and routine cards share one two-column row.
  const pair = HTML.slice(HTML.indexOf('id="summary-pair"'), HTML.indexOf('id="vmedia-card"'));
  assert.match(pair, /id="summary-card"[\s\S]*id="routine-card"/);
  assert.match(HTML, /\.summary-pair \{ display: grid; grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
  assert.match(HTML, /@media \(max-width: 760px\) \{ \.summary-pair \{ grid-template-columns: 1fr; \} \}/);
  // Buttons whose label changes hold every label, stacked, from the start.
  assert.match(HTML, /Text on the screen[\s\S]*?<\/details>\s*<details id="screen-raw-box"[^>]*>\s*<summary id="screen-raw-toggle">Raw JSON<\/summary>/);
  assert.match(HTML, /id="screen-console" class="btn btn-stack"[^>]*><span class="btn-label is-current" data-label="control">Take control<\/span><span class="btn-label" data-label="view" aria-hidden="true">Open console \(view only\)<\/span>/);
  assert.match(HTML, /\.btn-stack > \.btn-label \{ grid-area: 1 \/ 1;/);
});

// The text of each item of a list (an item holds its text in a .clamp-text span).
function items(list) {
  return list.children.map((item) => item.textContent || text(item));
}

// The label a button shows (a stacked button shows one of its spans).
function label(button) {
  const current = button.children.find((span) => /\bis-current\b/.test(span.className));
  return current ? current.textContent : button.textContent;
}

// The page with its scripts in one window, as servers.html loads them.
async function openPage(hash, summary, canControl = false, power = "on") {
  const nodes = Object.fromEntries([...HTML.matchAll(/id="([^"]+)"/g)].map(m => [m[1], element()]));
  for (const [id, node] of Object.entries(nodes)) node.id = id;
  nodes["servers-main"].children = SECTIONS.map((id) => nodes[id]);
  nodes["summary-title"].textContent = "Fleet summary";
  const document = documentDouble(nodes, { body: { dataset: { page: "servers" } }, readyState: "loading",
    createTextNode: (value) => ({ textContent: value, children: [] }) });
  const location = { hash, search: "", pathname: "/servers.html" };
  const pushed = [];
  const events = {};
  const fleet = { can_control: canControl, total: 2, counts: { attention: 2 }, poll_seconds: 120, agent: { provider: "anthropic" },
    servers: [{ name: "x10", host: "192.0.2.10", endpoint: { ipmi_port: 6623, redfish: "https://bmc:8443", driver: "supermicro-x9" }, access: "control", state: "attention", power, attention: ["VBAT is non-recoverable"] },
      { name: "x9-lab", host: "192.0.2.9", access: "read", state: "attention", power: "off", attention: ["FAN2 is warning"] }],
    summary: summary || { ...SUMMARY, servers: { ...SUMMARY.servers, x10: "<b>On</b>; VBAT is non-recoverable" } } };
  const context = vm.createContext({
    document, location, URLSearchParams, CustomEvent: CustomEventDouble, setTimeout() {}, clearTimeout() {},
    history: { pushState(state, title, url) { pushed.push(url); location.hash = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } },
    fetch: async (url) => ({ ok: true, status: 200, json: async () => (url === "/hub/api/routine" ? ROUTINE : fleet) }),
    addEventListener(type, callback) { events[type] = callback; },
  });
  for (const name of ["page_controls.js", "servers.js", "routine.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), context);
  }
  await document.ready();
  await settle();
  assert.equal(nodes["fleet-error"].textContent, "", "the page rendered without an error");
  return { nodes, document, location, events, pushed, context, fleet };
}

function expectFleetWide(nodes) {
  assert.equal(nodes["summary-title"].textContent, "Fleet summary");
  assert.equal(nodes["summary-headline"].textContent, SUMMARY.headline);
  assert.equal(nodes["summary-next"].children.length, 3);
  assert.equal(label(nodes["summary-rewrite"]), "Rewrite summary");
  assert.equal(nodes["summary-ask"].hidden, true);
  assert.equal(nodes["routine-title"].textContent, "Daily routine check");
  assert.equal(nodes["routine-headline"].textContent, "3 findings, 2 new on 2 servers.");
  assert.equal(nodes["routine-findings"].children.length, 3);
  assert.equal(nodes["routine-sessions"].children.length, 2);
  assert.equal(label(nodes["routine-run"]), "Run the check now");
  assert.equal(nodes["routine-report"].textContent, "Latest report");
  assert.equal(nodes["selected-server"].hidden, true);
  assert.deepEqual(nodes["servers-main"].children.map((node) => node.id), SECTIONS);
}

function expectX10(nodes) {
  assert.equal(nodes["summary-title"].textContent, "Agent summary · x10");
  // Model text goes in as text: the markup is shown, not parsed.
  assert.equal(nodes["summary-headline"].textContent, "<b>On</b>; VBAT is non-recoverable");
  assert.deepEqual(items(nodes["summary-next"]),
    ["Replace x10's CMOS battery.", "Clear x10 and x9-lab event logs after archiving."]);
  assert.match(nodes["summary-meta"].textContent, /from the fleet summary; 1 step is about other servers/);
  assert.equal(label(nodes["summary-rewrite"]), "Rewrite fleet summary");
  assert.equal(nodes["summary-ask"].hidden, false);
  assert.match(new URLSearchParams(nodes["summary-ask"].href.split("?")[1]).get("ask"), /^Summarize x10 /);
  assert.equal(nodes["routine-title"].textContent, "Daily routine check · x10");
  assert.equal(nodes["routine-headline"].textContent, "2 findings, 1 new on x10.");
  assert.deepEqual(items(nodes["routine-findings"]),
    ["New: VBAT is non-recoverable", "its BMC event log is 100% full"]);
  assert.deepEqual(nodes["routine-findings"].children.map((item) => item.attributes["data-tone"]), ["fault", "warn"]);
  assert.match(text(nodes["routine-sessions"]), /event log of x10/);
  assert.doesNotMatch(text(nodes["routine-sessions"]), /x9-lab/);
  assert.equal(nodes["routine-card"].dataset.state, "findings");
  assert.equal(label(nodes["routine-run"]), "Run the check now (all servers)");
  assert.equal(nodes["routine-report"].textContent, "Latest report (all servers)");
  assert.equal(nodes["selected-server"].hidden, false);
  // Focused: the server's own cards first, the fleet's header and the other servers at the bottom.
  assert.deepEqual(nodes["servers-main"].children.map((node) => node.id),
    ["selected-server", "fleet-error", "summary-pair", "vmedia-card", "screen-card", "fleet-head", "fleet-empty", "server-grid"]);
  assert.equal(nodes["servers-main"].dataset.layout, "focused");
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
  assert.deepEqual(items(nodes["routine-findings"]), ["New: FAN2 is warning"]);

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

// The card of a server in the grid, and the parts of it a person clicks.
function gridCard(nodes, name) {
  const card = nodes["server-grid"].children.find((node) => node.getAttribute("id") === "server-" + name);
  const title = card.children[0].children[0];
  const link = title.children[1].children[0];
  const check = card.children.at(-1).children[1].children[0];
  return { card, link, check };
}

const plain = { closest: () => null };                       // the card's text: not a control
const control = (tag) => ({ closest: (selector) => (selector.includes(tag) ? { tag } : null) });

test("only clicks outside a card's own controls select it", () => {
  assert.equal(selectsCard(plain), true);
  assert.equal(selectsCard(null), true);
  assert.equal(selectsCard(control("button")), false);
  assert.equal(selectsCard(control("a")), false);
  assert.equal(selectsCard(control("summary")), false);       // a details toggle
  assert.equal(selectsCard(control("[role='button']")), false);  // a long line that opens on a click
});

test("clicking another server's card selects it, and its own buttons do not", async () => {
  const { nodes, location, pushed, events } = await openPage("#server-x10");
  let card = gridCard(nodes, "x9-lab");
  assert.equal(card.card.dataset.selectable, "true");
  assert.equal(card.link.tag, "a");
  assert.equal(card.link.attributes.href, "#server-x9-lab");
  assert.equal(card.link.textContent, "x9-lab");
  assert.equal(nodes["selected-card"].children[0].dataset.selectable, undefined);  // the selected one is not a link

  // A click on a control inside the card (Check now, Ask the agent, a details toggle) is left to it.
  card.card.listeners.click({ target: control("button"), button: 0, preventDefault() { throw new Error("prevented"); } });
  assert.deepEqual(pushed, []);
  assert.equal(location.hash, "#server-x10");
  assert.equal(typeof card.check.listeners.click, "function");
  // A modified click is not a selection either.
  card.card.listeners.click({ target: plain, ctrlKey: true, preventDefault() { throw new Error("prevented"); } });
  assert.deepEqual(pushed, []);

  // Anywhere else on the card selects its server: a history entry, the page refocused.
  let prevented = false;
  card.card.listeners.click({ target: plain, button: 0, preventDefault() { prevented = true; } });
  assert.equal(prevented, true);
  assert.deepEqual(pushed, ["/servers.html#server-x9-lab"]);
  assert.equal(location.hash, "#server-x9-lab");
  assert.equal(nodes["selected-card"].children[0].getAttribute("id"), "server-x9-lab");
  assert.equal(nodes["summary-title"].textContent, "Agent summary · x9-lab");
  assert.equal(nodes["selected-heading"].focused, true);

  // The title link does the same from the keyboard (Enter on a link is a click); Ctrl-click opens a tab.
  card = gridCard(nodes, "x10");
  card.link.listeners.click({ ctrlKey: true, preventDefault() { throw new Error("prevented"); } });
  assert.equal(pushed.length, 1);
  card.link.listeners.click({ button: 0, preventDefault() {} });
  assert.deepEqual(pushed, ["/servers.html#server-x9-lab", "/servers.html#server-x10"]);
  assert.equal(nodes["selected-card"].children[0].getAttribute("id"), "server-x10");
  // Back returns to the server before.
  location.hash = "#server-x9-lab";
  events.popstate();
  assert.equal(nodes["selected-card"].children[0].getAttribute("id"), "server-x9-lab");
});

test("summary steps, findings and attention lines are cut to two lines until clicked", async () => {
  const { nodes } = await openPage("");
  const span = nodes["summary-next"].children[0].children[0];
  assert.equal(span.className, "clamp-text");
  assert.equal(span.textContent, SUMMARY.next[0]);
  assert.equal(nodes["routine-findings"].children[0].children[0].className, "clamp-text");
  const attention = gridCard(nodes, "x10").card.children.find((node) => node.className === "fleet-problems");
  assert.deepEqual(items(attention), ["VBAT is non-recoverable"]);
  assert.equal(attention.children[0].children[0].className, "clamp-text");
});

// page_controls.js on its own, with a document that lays items out as the test says.
function controls() {
  const frames = [];
  const spans = [];
  const document = documentDouble({}, {
    createElement(tag) {
      const node = element(tag);
      if (tag === "span") spans.push(node);
      return node;
    },
    querySelectorAll: () => spans.filter((node) => node.className === "clamp-text"),
  });
  const context = vm.createContext({ document, requestAnimationFrame: (callback) => frames.push(callback) });
  vm.runInContext(fs.readFileSync(path.join(__dirname, "../web/page_controls.js"), "utf8"), context);
  const layout = () => { while (frames.length) frames.shift()(); };
  return { api: context.kvmControls, context, layout };
}

test("a long item opens and closes on a click or a key, and a short one stays plain", () => {
  const { api, context, layout } = controls();
  const list = element("ul");
  const lines = ["Short.", "A very long finding ".repeat(20)];
  api.clampList(list, lines, { key: "findings", decorate: (item, index) => item.setAttribute("data-index", index) });
  assert.equal(list.hidden, false);
  assert.deepEqual(list.children.map((item) => item.attributes["data-index"]), ["0", "1"]);
  const [short, long] = list.children.map((item) => item.children[0]);
  short.scrollHeight = 20; short.clientHeight = 20;        // fits in two lines
  long.scrollHeight = 120; long.clientHeight = 40;         // cut off
  layout();
  assert.deepEqual(short.attributes, {});                  // plain text: no button, no tab stop
  assert.deepEqual(long.attributes, { role: "button", tabindex: "0", "aria-expanded": "false" });
  short.listeners.click();
  assert.equal(short.attributes["aria-expanded"], undefined);

  long.listeners.click();
  assert.equal(long.attributes["aria-expanded"], "true");
  long.listeners.click();
  assert.equal(long.attributes["aria-expanded"], "false");
  let prevented = 0;
  long.listeners.keydown({ key: "Enter", preventDefault() { prevented += 1; } });
  assert.equal(long.attributes["aria-expanded"], "true");
  long.listeners.keydown({ key: " ", preventDefault() { prevented += 1; } });
  assert.equal(long.attributes["aria-expanded"], "false");
  long.listeners.keydown({ key: "a", preventDefault() { prevented += 1; } });
  assert.equal(prevented, 2);

  // Selecting text in an open item is not a click that closes it.
  long.listeners.click();
  context.getSelection = () => ({ isCollapsed: false, anchorNode: long, toString: () => "long finding" });
  long.listeners.click();
  assert.equal(long.attributes["aria-expanded"], "true");
  delete context.getSelection;

  // The next poll redraws the list: the open item stays open, and laying it out again keeps it so.
  api.clampList(list, lines, { key: "findings" });
  const again = list.children[1].children[0];
  assert.equal(again.attributes["aria-expanded"], "true");
  again.scrollHeight = 120; again.clientHeight = 120;
  layout();
  assert.equal(again.attributes["aria-expanded"], "true");
  // The same text in another list is its own item.
  const other = element("ul");
  api.clampList(other, lines, { key: "steps" });
  assert.equal(other.children[1].children[0].attributes["aria-expanded"], undefined);
  api.clampList(other, [], { key: "steps" });
  assert.equal(other.hidden, true);
});

test("a stacked button keeps every label and shows one", () => {
  const { api } = controls();
  const button = element("button");
  button.className = "btn";
  api.setLabel(button, { idle: "Rewrite summary", busy: "Writing…" }, "busy");
  assert.equal(button.className, "btn btn-stack");
  assert.deepEqual(button.children.map((span) => [span.dataset.label, span.textContent, span.className,
    span.attributes["aria-hidden"]]), [["idle", "Rewrite summary", "btn-label", "true"], ["busy", "Writing…", "btn-label is-current", undefined]]);
  const spans = button.children;
  api.setLabel(button, { idle: "Rewrite fleet summary", busy: "Writing…" }, "idle");
  assert.equal(button.children, spans);                    // the same spans, relabelled
  assert.equal(api.currentLabel(button), "Rewrite fleet summary");
  assert.equal(button.className, "btn btn-stack");
});

function powerControls(nodes) {
  const group = nodes["selected-card"].children[0].children.find(child => child.className === "fleet-power");
  return { group, buttons: group ? group.children.filter(child => child.tag === "button") : [] };
}

function findIn(node, predicate) {
  if (!node) return undefined;
  if (predicate(node)) return node;
  for (const child of node.children || []) {
    const found = findIn(child, predicate);
    if (found) return found;
  }
  return undefined;
}

test("BMC power availability follows the reported power state", () => {
  assert.deepEqual(bmcPowerAvailability("on"), { on: false, soft: true, reset: true, cycle: true, off: true });
  assert.deepEqual(bmcPowerAvailability("off"), { on: true, soft: false, reset: false, cycle: false, off: false });
  for (const power of [null, undefined, "", "unknown", "powering-on"]) {
    assert.deepEqual(bmcPowerAvailability(power), { on: false, soft: false, reset: false, cycle: false, off: false });
  }
  assert.equal(powerUnavailableReason("on", "on"), "The server is already on.");
  assert.equal(powerUnavailableReason("cycle", "off"), "The server is already off.");
  assert.equal(powerUnavailableReason("on", null), "The BMC has not reported whether the server is on or off.");
});

test("power buttons disable inapplicable actions; power itself is the card's dot, not a pill", async () => {
  const on = await openPage("#server-x10", null, true, "on");
  let shown = powerControls(on.nodes);
  // The "Power: …" pill is gone: the dot in the card's title is the power indicator.
  assert.doesNotMatch(text(shown.group), /Power:/);
  const onCard = on.nodes["selected-card"].children[0];
  const onDot = findIn(onCard, (node) => node.className === "fleet-dot");
  assert.equal(onDot.attributes["data-power"], "on");
  assert.equal(onDot.attributes["aria-label"], "Power on");
  assert.equal(onDot.attributes["aria-hidden"], undefined);
  assert.equal(findIn(onCard, (node) => node.className === "fleet-dot-note"), undefined);
  // The attention badge names its severity.
  assert.match(text(findIn(onCard, (node) => node.className === "status-badge")), /CRITICAL - needs attention/);
  assert.deepEqual(shown.buttons.map(button => button.textContent),
    ["Power on", "Shut down", "Hard reset", "Power cycle", "Force off", "Blink identify LED (15 s)"]);
  assert.deepEqual(shown.buttons.map(button => button.disabled), [true, false, false, false, false, false]);
  assert.equal(shown.buttons[0].title, "The server is already on.");
  assert.match(text(shown.group), /Hard reset keeps power applied; power cycle removes power first/);

  const off = await openPage("#server-x10", null, true, "off");
  shown = powerControls(off.nodes);
  assert.doesNotMatch(text(shown.group), /Power:/);
  const offCard = off.nodes["selected-card"].children[0];
  assert.equal(findIn(offCard, (node) => node.className === "fleet-dot").attributes["data-power"], "off");
  assert.equal(findIn(offCard, (node) => node.className === "fleet-dot-note"), undefined);
  assert.deepEqual(shown.buttons.map(button => button.disabled), [false, true, true, true, true, false]);
  assert.equal(shown.buttons[1].title, "The server is already off.");
  assert.match(text(shown.group), /Only Power on is available while the server is off/);

  const unknown = await openPage("#server-x10", null, true, null);
  shown = powerControls(unknown.nodes);
  assert.doesNotMatch(text(shown.group), /Power:/);
  const unknownCard = unknown.nodes["selected-card"].children[0];
  const unknownDot = findIn(unknownCard, (node) => node.className === "fleet-dot");
  assert.equal(unknownDot.attributes["data-power"], "unknown");
  assert.equal(unknownDot.attributes["aria-label"], "Power unknown");
  // Only now does the note appear next to the dot: the dot alone cannot say why.
  assert.equal(findIn(unknownCard, (node) => node.className === "fleet-dot-note").textContent, "Power unknown");
  assert.deepEqual(shown.buttons.map(button => button.disabled), [true, true, true, true, true, false]);
  assert.equal(shown.buttons[0].title, "The BMC has not reported whether the server is on or off.");
  assert.match(text(shown.group), /until the BMC reports whether the server is on or off/);
});

test("power actions are for the selected writable BMC only and require confirmation", async () => {
  const viewer = await openPage("#server-x10");
  assert.doesNotMatch(text(viewer.nodes["selected-card"]), /Force off/);
  const { nodes, context, location, events } = await openPage("#server-x10", null, true);
  const selected = nodes["selected-card"];
  const controls = () => powerControls(nodes).group;
  const buttons = () => powerControls(nodes).buttons;
  const hardReset = () => buttons().find(button => button.textContent === "Hard reset");
  assert.match(text(selected), /BMC · 192.0.2.10/);
  assert.deepEqual(buttons().map(item => item.textContent),
    ["Power on", "Shut down", "Hard reset", "Power cycle", "Force off", "Blink identify LED (15 s)"]);
  const requests = [];
  const original = context.fetch;
  context.fetch = async (url, options) => {
    if (options?.method === "POST") requests.push([url, JSON.parse(options.body)]);
    return original(url, options);
  };
  const prompts = [];
  context.prompt = message => {
    prompts.push(message);
    assert.match(message, /Hard reset x10 .*192.0.2.10.*6623.*bmc:8443/);
    assert.match(message, /without cutting power/);
    assert.match(message, /Unsaved data/);
    assert.match(message, /Type x10 to confirm/);
    return "x9-lab";
  };
  await hardReset().listeners.click();
  assert.equal(requests.length, 0);
  assert.equal(prompts.length, 1);
  context.prompt = () => "x10 ";
  await hardReset().listeners.click();
  assert.equal(requests.length, 0);
  context.prompt = () => "x10";
  const sent = hardReset().listeners.click();
  assert.ok(hardReset().disabled);
  await sent;
  await settle();
  assert.deepEqual(requests, [["/hub/api/bmc/x10/power",
    { action: "reset", confirm: { action: "reset", server: "x10", host: "192.0.2.10",
      endpoint: { ipmi_port: 6623, redfish: "https://bmc:8443", driver: "supermicro-x9" } } }],
    ["/hub/api/fleet/refresh", { server: "x10" }]]);
  assert.match(text(selected), /Hard reset sent/);
  location.hash = "#server-x9-lab";
  events.hashchange();
  assert.equal(controls(), undefined);
  assert.doesNotMatch(text(selected), /Hard reset sent/);
});

test("the identify request is timed, target-bound and single-submission", async () => {
  const { nodes, context } = await openPage("#server-x10", null, true);
  const selected = nodes["selected-card"];
  const identify = () => powerControls(nodes).buttons.find(button => /identify LED/.test(button.textContent));
  const requests = [];
  const original = context.fetch;
  context.fetch = async (url, options) => {
    if (options?.method === "POST") requests.push([url, JSON.parse(options.body)]);
    return original(url, options);
  };
  context.confirm = message => {
    assert.match(message, /identify LED of x10 .*192.0.2.10/);
    return true;
  };
  const sent = identify().listeners.click();
  assert.ok(identify().disabled);  // a second click while pending cannot submit again
  await sent;
  await settle();
  assert.deepEqual(requests, [["/hub/api/bmc/x10/identify",
    { seconds: 15, confirm: { seconds: 15, server: "x10", host: "192.0.2.10", endpoint: { driver: "supermicro-x9", ipmi_port: 6623, redfish: "https://bmc:8443" } } }]]);
  assert.match(text(selected), /Identify request accepted/);
  // the physical observation stays a separate, unfilled field — the page cannot see the LED
  assert.match(text(selected), /LED seen blinking: not observed/);
  // a driver note (Redfish: no timed blink) replaces the automatic-shutoff promise
  const noted = await openPage("#server-x10", null, true);
  const notedIdentify = () => powerControls(noted.nodes).buttons.find(button => /identify LED/.test(button.textContent));
  const originalNoted = noted.context.fetch;
  noted.context.fetch = async (url, options) => {
    if (options?.method === "POST" && url.includes("/identify")) {
      return { ok: true, status: 200, json: async () => ({ note: "Redfish has no timed blink; the LED stays on until turned off (seconds=0)" }) };
    }
    return originalNoted(url, options);
  };
  noted.context.confirm = () => true;
  await notedIdentify().listeners.click();
  await settle();
  const notedText = text(noted.nodes["selected-card"]);
  assert.match(notedText, /stays on until turned off/);
  assert.doesNotMatch(notedText, /The LED blinks for 15 seconds\."/);
  // declined confirmation sends nothing
  context.confirm = () => false;
  requests.length = 0;
  await identify().listeners.click();
  assert.equal(requests.length, 0);
});

const MEMTEST_ISO = "smb://192.0.2.5/vmedia/memtest86plus.iso";

function memtestControls(nodes) {
  const group = nodes["selected-card"].children[0].children.find(child => child.className === "fleet-memtest");
  const button = group ? group.children.find(child => child.tag === "button") : undefined;
  const message = group ? group.children.find(child => child.attributes.id === "fleet-memtest-message") : undefined;
  return { group, button, message };
}

async function openMemtestPage({ power = "on", memtestImage = MEMTEST_ISO, canControl = true, access = "control",
  checkedEpoch = 100, postResponder = null, hash = "#server-x10" } = {}) {
  const nodes = Object.fromEntries([...HTML.matchAll(/id="([^"]+)"/g)].map(m => [m[1], element()]));
  for (const [id, node] of Object.entries(nodes)) node.id = id;
  nodes["servers-main"].children = SECTIONS.map((id) => nodes[id]);
  const document = documentDouble(nodes, { body: { dataset: { page: "servers" } }, readyState: "loading",
    createTextNode: (value) => ({ textContent: value, children: [] }) });
  const location = { hash, search: "", pathname: "/servers.html" };
  const requests = [];
  const fleet = { can_control: canControl, total: 2, counts: { attention: 2 }, poll_seconds: 120, agent: { provider: "anthropic" },
    servers: [{ name: "x10", host: "192.0.2.10", endpoint: { driver: "supermicro-x9", ipmi_port: 6623, redfish: "https://bmc:8443" },
      access, state: "off", power, attention: [], memtest_image: memtestImage, checked_epoch: checkedEpoch },
    { name: "x9-lab", host: "192.0.2.9", access: "read", state: "off", power: "off", attention: [] }],
    summary: SUMMARY };
  const context = vm.createContext({
    document, location, URLSearchParams, CustomEvent: CustomEventDouble, setTimeout() {}, clearTimeout() {},
    confirm: () => { throw new Error("unexpected confirm"); },
    history: { pushState(state, title, url) { location.hash = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } },
    fetch: async (url, options) => {
      if (options?.method === "POST") {
        const body = JSON.parse(options.body || "{}");
        requests.push([url, body]);
        if (postResponder) return postResponder(url, body);
      }
      return { ok: true, status: 200, json: async () => (url === "/hub/api/routine" ? ROUTINE : fleet) };
    },
    addEventListener() {},
  });
  for (const name of ["page_controls.js", "servers.js", "routine.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), context);
  }
  await document.ready();
  await settle();
  return { nodes, context, requests, fleet };
}

test("memtest availability requires confirmed off power and a configured image", () => {
  assert.deepEqual(memtestAvailability({ power: "on", memtest_image: MEMTEST_ISO }), {
    available: false, state: "on", image: MEMTEST_ISO,
    reason: "Power down this server before running memtest.",
  });
  for (const power of [null, undefined, "", "unknown", "powering-on"]) {
    const check = memtestAvailability({ power, memtest_image: MEMTEST_ISO });
    assert.equal(check.available, false);
    assert.equal(check.state, "unknown");
    assert.match(check.reason, /confirm this server is powered off/i);
  }
  assert.equal(memtestUnavailableReason({ power: "off", memtest_image: "" }),
    "No memtest image is configured for this server. Set memtest_image under vmedia_sources in bmc-targets.ini.");
  assert.deepEqual(memtestAvailability({ power: "off", memtest_image: MEMTEST_ISO }), {
    available: true, state: "ready", image: MEMTEST_ISO, reason: "",
  });
});

test("Run memtest is greyed out and explains why on hover and click when on, unknown or unconfigured", async () => {
  const on = await openMemtestPage({ power: "on" });
  const onUi = memtestControls(on.nodes);
  assert.equal(onUi.button.textContent, "Run memtest");
  assert.equal(onUi.button.disabled, false, "uses aria-disabled so hover and click still fire");
  assert.equal(onUi.button.getAttribute("aria-disabled"), "true");
  assert.match(onUi.button.className, /\bis-unavailable\b/);
  assert.equal(onUi.button.title, "Power down this server before running memtest.");
  assert.equal(onUi.button.getAttribute("aria-describedby"), "fleet-memtest-message");
  await onUi.button.listeners.click();
  assert.equal(on.requests.length, 0);
  const onAfter = memtestControls(on.nodes);
  assert.equal(onAfter.message.attributes.role, "alert");
  assert.equal(onAfter.message.textContent, "Power down this server before running memtest.");

  const unknown = await openMemtestPage({ power: null });
  const unknownUi = memtestControls(unknown.nodes);
  assert.equal(unknownUi.button.getAttribute("aria-disabled"), "true");
  assert.match(unknownUi.button.className, /\bis-unavailable\b/);
  assert.match(unknownUi.button.title, /Confirm this server is powered off/i);
  await unknownUi.button.listeners.click();
  assert.equal(unknown.requests.length, 0);
  const unknownAfter = memtestControls(unknown.nodes);
  assert.equal(unknownAfter.message.attributes.role, "alert");
  assert.match(unknownAfter.message.textContent, /Confirm this server is powered off/i);

  const missing = await openMemtestPage({ power: "off", memtestImage: null });
  const missingUi = memtestControls(missing.nodes);
  assert.equal(missingUi.button.getAttribute("aria-disabled"), "true");
  assert.match(missingUi.button.className, /\bis-unavailable\b/);
  assert.match(missingUi.button.title, /No memtest image is configured/);
  await missingUi.button.listeners.click();
  assert.equal(missing.requests.length, 0);
  assert.equal(memtestControls(missing.nodes).message.attributes.role, "alert");
  assert.match(memtestControls(missing.nodes).message.textContent, /memtest_image/);
});

test("Run memtest is hidden from viewers and read-only targets", async () => {
  const viewer = await openMemtestPage({ power: "off", canControl: false });
  assert.equal(memtestControls(viewer.nodes).group, undefined);
  const readonly = await openMemtestPage({ power: "off", access: "read" });
  assert.equal(memtestControls(readonly.nodes).group, undefined);
});

test("Run memtest on a powered-off server confirms, submits once, and surfaces 409 rejections", async () => {
  const ready = await openMemtestPage({ power: "off" });
  const ui = memtestControls(ready.nodes);
  assert.equal(ui.button.getAttribute("aria-disabled"), undefined);
  assert.doesNotMatch(ui.button.className, /\bis-unavailable\b/);
  const confirmations = [];
  ready.context.confirm = (message) => {
    confirmations.push(message);
    assert.match(message, /Run memtest on x10/);
    assert.match(message, new RegExp(MEMTEST_ISO.replace(/[/.:]/g, "\\$&")));
    assert.match(message, /one-time CD boot override/);
    assert.match(message, /re-check that the BMC reports power off/);
    return false;
  };
  await ui.button.listeners.click();
  assert.equal(confirmations.length, 1);
  assert.equal(ready.requests.length, 0);

  ready.context.confirm = () => true;
  const first = memtestControls(ready.nodes).button.listeners.click();
  const second = memtestControls(ready.nodes).button.listeners.click();
  await Promise.all([first, second]);
  await settle();
  assert.deepEqual(ready.requests, [
    ["/hub/api/vmedia/x10", { action: "memtest", confirm: { server: "x10", image: MEMTEST_ISO } }],
    ["/hub/api/fleet/refresh", { server: "x10" }],
  ]);
  const done = memtestControls(ready.nodes);
  assert.match(done.message.textContent, /Command accepted; boot result unknown/);
  assert.doesNotMatch(done.message.textContent, /booted successfully|memtest passed/i);
  assert.equal(done.button.getAttribute("aria-disabled"), "true");

  await done.button.listeners.click();
  assert.equal(ready.requests.length, 2, "stale submission blocks immediate retry until refreshed");

  const conflicted = await openMemtestPage({
    power: "off",
    postResponder: async (url) => url.endsWith("/vmedia/x10")
      ? { ok: false, status: 409, json: async () => ({ error: "boot stopped at power_state: power down this server first" }) }
      : { ok: true, status: 202, json: async () => ({ checking: ["x10"] }) },
  });
  conflicted.context.confirm = () => true;
  await memtestControls(conflicted.nodes).button.listeners.click();
  await settle();
  const failed = memtestControls(conflicted.nodes);
  assert.equal(failed.message.attributes.role, "alert");
  assert.match(failed.message.textContent, /power down this server first/);
  assert.equal(conflicted.requests.length, 2, "triggers refresh after 409 rejection");
});

const { selectHottestTemp, serverVitalsModel, formatUptime } = require("../web/server_vitals.js");

function vitalsById(container) {
  return Object.fromEntries(container.children.map((row) => [row.dataset.vital, row]));
}

async function openVitalsPage({ serverOverrides = {}, recovery = null, hash = "#server-x10", nowMs = 1_800_000_000_000 } = {}) {
  const nodes = Object.fromEntries([...HTML.matchAll(/id="([^"]+)"/g)].map((m) => [m[1], element()]));
  for (const [id, node] of Object.entries(nodes)) node.id = id;
  delete nodes["ui-settings-btn"];
  nodes["servers-main"].children = SECTIONS.map((id) => nodes[id]);
  const document = documentDouble(nodes, { body: { dataset: { page: "servers" } }, readyState: "loading",
    createTextNode: (value) => ({ textContent: value, children: [] }) });
  const location = { hash, search: "", pathname: "/servers.html" };
  const fleet = {
    can_control: false, total: 2, counts: { ok: 2 }, poll_seconds: 120, agent: { provider: "off" },
    servers: [
      {
        name: "x10", host: "192.0.2.10", access: "read", state: "ok", power: "on", attention: [],
        hottest: { name: "CPU1 Temp", value: 47, status: "ok" },
        checked_epoch: nowMs / 1000 - 15,
        ...serverOverrides,
      },
      { name: "x9-lab", host: "192.0.2.9", access: "read", state: "ok", power: "off", attention: [] },
    ],
    summary: null,
  };
  const storageData = new Map();
  const localStorage = {
    getItem: (key) => (storageData.has(key) ? storageData.get(key) : null),
    setItem: (key, value) => storageData.set(key, String(value)),
    removeItem: (key) => storageData.delete(key),
  };
  const events = {};
  const FakeDate = Object.assign(function () { return new Date(nowMs); }, { now: () => nowMs, parse: Date.parse });
  const context = vm.createContext({
    document, location, localStorage, URLSearchParams, CustomEvent: CustomEventDouble, Date: FakeDate,
    setTimeout() {}, clearTimeout() {},
    history: { pushState(state, title, url) { location.hash = url.includes("#") ? url.slice(url.indexOf("#")) : ""; } },
    fetch: async (url) => {
      if (url === "/hub/api/agent/recovery") {
        return recovery ? { ok: true, status: 200, json: async () => recovery }
          : { ok: false, status: 404, json: async () => ({}) };
      }
      return { ok: true, status: 200, json: async () => (url === "/hub/api/routine" ? ROUTINE : fleet) };
    },
    addEventListener(type, callback) { events[type] = callback; },
  });
  context.window = context;
  for (const name of ["ui_prefs.js", "page_controls.js", "server_vitals.js", "servers.js", "routine.js"]) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, "../web", name), "utf8"), context);
  }
  await document.ready();
  await settle();
  return { nodes, document, context, location, events };
}

test("selected server vitals strip shows real hottest temp, OS check, honest Not reported metrics, and switches C/F live", async () => {
  const { nodes, context, location, events } = await openVitalsPage({
    recovery: {
      monitor: {
        x10: { os_check: "ssh:192.0.2.10:22", last_check: { ok: true, detail: "SSH-2.0-OpenSSH", latency_ms: 12 } },
      },
    },
  });
  const strip = nodes["selected-vitals"];
  assert.equal(strip.hidden, false);
  let rows = vitalsById(strip);
  assert.deepEqual(Object.keys(rows), ["cpu", "memory", "storage", "hottest", "os", "uptime"]);
  assert.match(text(rows.cpu), /CPU usage.*Not reported.*No OS agent/);
  assert.match(text(rows.memory), /Memory usage.*Not reported.*No OS agent/);
  assert.match(text(rows.storage), /Storage usage.*Not reported.*No OS agent/);
  assert.match(text(rows.hottest), /47 °C.*CPU1 Temp · just now/);
  assert.match(text(rows.os), /Not reported.*OS check: OK · 12 ms/);
  assert.match(text(rows.uptime), /Uptime.*Not reported.*No OS agent/);
  // No power dot duplicated inside the vitals strip.
  assert.equal(findIn(strip, (node) => node.className === "fleet-dot"), undefined);

  // Switch temperature unit to Fahrenheit via uiPrefs: live kvm-temp-unit update re-renders 47 °C -> 116.6 °F.
  context.uiPrefs.set("tempUnit", "F");
  rows = vitalsById(strip);
  assert.match(text(rows.hottest), /116\.6 °F/);
  assert.doesNotMatch(text(rows.hottest), /47 °C/);

  // Switching to an unconfigured server shows OS check: Not configured and No temp reported.
  location.hash = "#server-x9-lab";
  events.hashchange();
  rows = vitalsById(strip);
  assert.match(text(rows.hottest), /No temp reported/);
  assert.match(text(rows.os), /Not reported.*OS check: Not configured/);

  // Returning to no focus hides the selected vitals strip.
  location.hash = "";
  events.hashchange();
  assert.equal(strip.hidden, true);
});

test("vitals strip formats reported target usage as used/max without duplicate total rows and renders XSS safely", () => {
  const nowS = 1_800_000_000;
  const server = {
    name: "x10",
    hottest: { name: "CPU1 Temp", value: 47, status: "ok" },
    checked_epoch: nowS - 600,  // stale (> 300 s)
    os_name: "<script>alert(1)</script> Debian 12",
    usage: {
      cpu: { used: 3.5, max: 16, unit: "cores" },
      memory: { used_bytes: 16 * 1024 ** 3, total_bytes: 64 * 1024 ** 3 },
      storage: { used_bytes: 100 * 1024 ** 3, total_bytes: 500 * 1024 ** 3 },
      uptime_s: 90120,
    },
  };
  assert.equal(formatUptime(90120), "1d 1h 2m");
  const items = serverVitalsModel(server, { tempUnit: "C", nowS, pollSeconds: 120 });
  const byId = Object.fromEntries(items.map((item) => [item.id, item]));
  assert.deepEqual(items.map((item) => item.id), ["cpu", "memory", "storage", "hottest", "os", "uptime"]);
  assert.equal(byId.cpu.value, "3.5 / 16 cores (22%)");
  assert.equal(byId.memory.value, "16.0 / 64.0 GiB (25%)");
  assert.equal(byId.storage.value, "100 / 500 GiB (20%)");
  assert.equal(byId.hottest.badge, "stale");
  assert.equal(byId.hottest.tone, "warn");
  assert.equal(byId.os.value, "<script>alert(1)</script> Debian 12");
  assert.equal(byId.uptime.value, "1d 1h 2m");
});

test("hottest sensor rejects non-Celsius, malformed, and unavailable readings and escapes labels", async () => {
  const nowS = 1_800_000_000;
  // Raw sensor arrays must have explicit Celsius units; F/missing/NaN/bool/unavailable are ignored.
  assert.equal(selectHottestTemp({ name: "x10" }, {
    nowS,
    sensors: [
      { name: "HotF", value: 180, unit: "F", status: "ok" },
      { name: "HotDegF", value: 160, unit: "°F", status: "ok" },
      { name: "Kelvin", value: 330, unit: "K", status: "ok" },
      { name: "NoUnit", value: 200 },
      { name: "NaN", value: NaN, unit: "C" },
      { name: "Bool", value: true, unit: "C" },
      { name: "Unavail", value: 99, unit: "C", status: "unavailable" },
    ],
  }), null);
  // Explicit non-Celsius unit on legacy server.hottest is rejected too.
  assert.equal(selectHottestTemp({ name: "x10", hottest: { name: "HotF", value: 180, unit: "F" } }, { nowS }), null);

  // Valid Celsius sensor beats hotter-numbered F sensor; XSS label is kept literal as text.
  const picked = selectHottestTemp({ name: "x10" }, {
    nowS,
    observedAt: nowS - 10,
    sensors: [
      { name: "HotF", value: 180, unit: "F", status: "ok" },
      { name: "<img src=x onerror=1>", value: 42, unit: "degrees C", status: "warning" },
    ],
  });
  assert.equal(picked.name, "<img src=x onerror=1>");
  assert.equal(picked.valueC, 42);
  assert.equal(picked.unit, "C");
  assert.equal(picked.status, "warning");
  assert.equal(picked.stale, false);

  const xss = await openVitalsPage({
    serverOverrides: { hottest: { name: "<img src=x>", value: 42, status: "warning" }, checked_epoch: nowS - 900 },
    nowMs: nowS * 1000,
  });
  const hottestRow = vitalsById(xss.nodes["selected-vitals"]).hottest;
  assert.equal(hottestRow.dataset.tone, "warn");
  assert.match(text(hottestRow), /<img src=x>/);
  assert.match(text(hottestRow), /stale/);
});

test("vitals strip reflects node_exporter pending CPU, stale badge, and scrape errors honestly", () => {
  const pending = serverVitalsModel({
    name: "x9-lab",
    os_name: "Ubuntu 24.04",
    usage: {
      source: "node_exporter",
      stale: false,
      error: null,
      memory: { used_bytes: 8 * 1024 ** 3, total_bytes: 32 * 1024 ** 3 },
      uptime_s: 3660,
    },
  }, { tempUnit: "C" });
  const p = Object.fromEntries(pending.map((item) => [item.id, item]));
  assert.equal(p.cpu.value, "Pending");
  assert.equal(p.cpu.detail, "Waiting for next sample");
  assert.equal(p.memory.value, "8.0 / 32.0 GiB (25%)");
  assert.equal(p.memory.badge, "");
  assert.equal(p.storage.value, "Not reported");
  assert.equal(p.storage.detail, "Not in exporter output");
  assert.equal(p.os.value, "Ubuntu 24.04");
  assert.equal(p.uptime.value, "1h 1m");

  const stale = serverVitalsModel({
    name: "x9-lab",
    usage: {
      source: "node_exporter",
      stale: true,
      error: "timed out",
      cpu: { percent: 25 },
    },
  }, { tempUnit: "C" });
  const s = Object.fromEntries(stale.map((item) => [item.id, item]));
  assert.equal(s.cpu.value, "25%");
  assert.equal(s.cpu.badge, "stale");
  assert.equal(s.cpu.tone, "warn");
  assert.equal(s.memory.value, "Not reported");
  assert.equal(s.memory.detail, "timed out");
  assert.equal(s.memory.tone, "warn");
});

test("a filtered fleet never offers setup and removing the last server restores the link", async () => {
  const { nodes, document, location, fleet } = await openPage("");
  location.search = "?filter=attention";
  for (const server of fleet.servers) server.state = "ok";
  document.dispatchEvent({ type: "visibilitychange" });
  await settle();
  assert.equal(nodes["fleet-empty"].hidden, false);
  assert.equal(nodes["fleet-filter-empty"].hidden, false);
  assert.equal(nodes["fleet-unconfigured"].hidden, true);
  fleet.total = 0;
  fleet.servers = [];
  document.dispatchEvent({ type: "visibilitychange" });
  await settle();
  assert.equal(nodes["fleet-filter-empty"].hidden, true);
  assert.equal(nodes["fleet-unconfigured"].hidden, false);
  assert.match(HTML, /<a id="fleet-setup-link"[^>]+href="#fleet-setup"/);
  assert.match(HTML, /<section id="fleet-setup"[^>]+tabindex="-1"/);
  assert.match(HTML, /\/etc\/kvm\/bmc-targets\.ini/);
  assert.match(HTML, /operator role alone cannot change/);
});
