// The Overview vitals strip and telemetry history share the panel with the other tabs:
// panel_tabs.js owns a section's hidden flag, overview.js only its content. History graphs
// must always belong to the console's current target.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");

const web = (name) => fs.readFileSync(path.join(__dirname, "..", "web", name), "utf8");
const flush = async () => { await settle(); await settle(); };
const history = (name) => ({ ok: true, json: async () => ({ series: { [`fan.${name}-fan`]: [[1000, 4000]] } }) });
// Only elements index.html really has: the history heading and graphs share one wrapper.
const HAS_CONTENT = web("index.html").includes('id="overview-history-content"');
const layoutFor = (server) => ({ detail: { racks: [{ items: [{ console: true, server }] }] } });

async function load({ hash = "#console=x10", answer } = {}) {
  const section = (tab, hidden) => Object.assign(element("section"), { dataset: { panelTab: tab }, hidden });
  const button = (tab) => Object.assign(element("button"),
    { dataset: { tabButton: tab }, click() { this.listeners.click(); } });
  const vitals = section("overview", true);
  const historySection = section("overview", true);
  const nodes = {
    "overview-vitals-section": vitals, "overview-vitals": element("dl"),
    "overview-history-section": historySection,
    "overview-history-content": HAS_CONTENT ? Object.assign(element(), { hidden: true }) : null,
    "overview-history-body": element(), "overview-history-meta": element(),
  };
  const tabs = [button("overview"), button("control")];
  const sections = [vitals, historySection, section("control", true)];
  const scene = { listeners: {}, addEventListener(name, handler) { this.listeners[name] = handler; } };
  const fetched = [];
  const timers = [];
  const windowListeners = {};
  const document = documentDouble(nodes, {
    createTextNode: (value) => Object.assign(element("#text"), { textContent: value }),
    querySelector: (selector) => selector === ".rack-scene" ? scene : null,
    querySelectorAll: (selector) => selector === "[data-tab-button]" ? tabs
      : selector === "[data-panel-tab]" ? sections : [],
  });
  const context = vm.createContext({
    document, CustomEvent: CustomEventDouble, location: { hash },
    setInterval: (handler) => timers.push(handler),
    addEventListener: (name, handler) => (windowListeners[name] ||= []).push(handler),
    consoleFleetBmc: () => null,
    fetch: async (url) => {
      fetched.push(url);
      const name = url.split("/").pop();
      return answer ? answer(name) : history(name);
    },
  });
  context.window = context;
  for (const file of ["server_vitals.js", "telemetry_graphs.js", "overview.js", "panel_tabs.js"]) {
    vm.runInContext(web(file), context);
  }
  await document.ready();
  await flush();

  const content = nodes["overview-history-content"];
  const cardShown = () => !historySection.hidden && !content?.hidden;
  return {
    cardShown,
    nodes, vitals, historySection, fetched, timers,
    open: (tab) => tabs[tab === "overview" ? 0 : 1].click(),
    status(servers) {
      document.dispatchEvent(new CustomEventDouble("console:status",
        { detail: { updatedAt: 0, fleet: { servers } } }));
    },
    async go(next) {
      context.location.hash = next;
      for (const handler of windowListeners.hashchange) handler();
      await flush();
    },
    async layout(server) { scene.listeners["rack:layout"](layoutFor(server)); await flush(); },
    // What the operator can read in the history card, on the Overview tab.
    graphs: () => cardShown() ? text(nodes["overview-history-body"]) : "",
  };
}

test("a vitals update does not put the Overview section on another tab", async () => {
  const page = await load();
  page.open("control");
  page.status([{ name: "x10" }]);
  assert.equal(page.vitals.hidden, true);
  page.open("overview");
  assert.equal(page.vitals.hidden, false);
  assert.equal(page.nodes["overview-vitals"].hidden, false);
});

test("the periodic history refresh does not put the section on another tab", async () => {
  const page = await load();
  assert.match(page.graphs(), /x10-fan/);
  page.open("control");
  page.timers[0]();
  await flush();
  assert.equal(page.historySection.hidden, true);
  page.open("overview");
  assert.match(page.graphs(), /x10-fan/);
});

test("with no target, opening Overview shows no history heading or vitals", async () => {
  const page = await load({ hash: "#console" });
  page.status([]);
  page.open("control");
  page.open("overview");
  assert.equal(page.cardShown(), false);
  assert.equal(page.nodes["overview-vitals"].hidden, true);
});

test("the old target's graphs are cleared before the new target's history answers", async () => {
  let release;
  const page = await load({
    answer: (name) => name === "x9" ? new Promise((resolve) => { release = resolve; }) : history(name),
  });
  await page.go("#console=x9");
  assert.equal(page.graphs(), "");
  assert.doesNotMatch(text(page.nodes["overview-history-body"]), /x10-fan/);
  release(history("x9"));
  await flush();
  assert.match(page.graphs(), /x9-fan/);
});

test("a failed history fetch leaves no graphs, also after switching tabs", async () => {
  const page = await load({ answer: (name) => name === "x9" ? { ok: false, status: 503 } : history(name) });
  await page.go("#console=x9");
  page.open("control");
  page.open("overview");
  assert.equal(page.cardShown(), false);
  assert.doesNotMatch(text(page.nodes["overview-history-body"]), /x10-fan/);
});

test("a failed refresh of the same target drops the graphs that can no longer be called current", async () => {
  let fail = false;
  const page = await load({ answer: (name) => fail ? { ok: false, status: 503 } : history(name) });
  fail = true;
  page.timers[0]();
  await flush();
  assert.equal(page.graphs(), "");
  assert.doesNotMatch(text(page.nodes["overview-history-body"]), /x10-fan/);
});

test("history follows the rack's console assignment as it arrives and changes", async () => {
  const page = await load({ hash: "#console" });
  assert.deepEqual(page.fetched, []);
  await page.layout("x10");
  assert.match(page.graphs(), /x10-fan/);
  await page.layout("x10");  // the rack re-announces its layout on every render
  assert.equal(page.fetched.length, 1);
  await page.layout("x9");
  assert.match(page.graphs(), /x9-fan/);
  await page.layout(null);
  assert.equal(page.graphs(), "");
});

test("a rack assignment does not refetch while the URL names the server", async () => {
  const page = await load();
  await page.layout("x9");
  assert.deepEqual(page.fetched, ["/hub/api/telemetry/x10"]);
});

test("the history heading and graphs sit inside the wrapper overview.js hides", () => {
  assert.match(web("index.html"),
    /<section id="overview-history-section"[^>]*>\s*<div id="overview-history-content" hidden>\s*<div class="section-title">[\s\S]*?id="overview-history-body"[^>]*><\/div>\s*<\/div>\s*<\/section>/);
});
