const test = require("node:test");
const assert = require("node:assert/strict");
const { toneFor, stateLabel, ago, countsLine, factsFor, compactLine, askQuestion, hubLink, powerIndicator } = require("../web/servers.js");

test("server states map to tones and labels", () => {
  assert.equal(toneFor({ state: "unreachable" }), "fault");
  assert.equal(toneFor({ state: "attention", attention: ["FAN2 is warning"] }), "warn");
  assert.equal(toneFor({ state: "attention", attention: ["FANA is critical"] }), "fault");
  assert.equal(toneFor({ state: "ok" }), "ok");
  assert.equal(toneFor({ state: "off" }), "off");
  assert.equal(stateLabel({ state: "unknown", checking: true, checked: null }), "Checking…");
  assert.equal(stateLabel({ state: "attention", checking: true, checked: "t", attention: ["FAN2 is warning"] }),
    "WARNING - needs attention");
  assert.equal(stateLabel({ state: "attention", checking: true, checked: "t", attention: ["VBAT is non-recoverable"] }),
    "CRITICAL - needs attention");
  assert.equal(stateLabel({ state: "attention", checked: "t", attention: ["a drive fault"] }), "CRITICAL - needs attention");
});

test("the fleet dot is a power indicator", () => {
  assert.deepEqual(powerIndicator("on"), { state: "on", label: "Power on" });
  assert.deepEqual(powerIndicator("off"), { state: "off", label: "Power off" });
  for (const power of [null, undefined, "", "unknown", "powering-on"]) {
    assert.deepEqual(powerIndicator(power), { state: "unknown", label: "Power unknown" });
  }
});

test("ages and counts read naturally", () => {
  assert.equal(ago(null, 100), "never");
  assert.equal(ago(100, 110), "just now");
  assert.equal(ago(100, 100 + 300), "5 min ago");
  assert.equal(ago(100, 100 + 7200), "2 h ago");
  assert.equal(countsLine({ attention: 1, ok: 2 }, 3), "3 servers: 1 needs attention, 2 healthy");
  assert.equal(countsLine({ attention: 2, unreachable: 1 }, 3), "3 servers: 2 need attention, 1 unreachable");
  assert.equal(countsLine({}, 0), "No servers configured");
});

test("compact lines prefer the agent's note, then problems, then facts", () => {
  const server = { name: "x9", state: "ok", power: "on", hottest: { name: "CPU1 Temp", value: 41 }, fan_mode: "standard",
    bmc: "supermicro-x9" };
  assert.equal(compactLine(server, "All fine."), "All fine.");
  assert.equal(compactLine(server), "Power on · Hottest CPU1 Temp 41 °C · Fans standard");
  assert.equal(compactLine({ state: "attention", attention: ["FANA is critical", "drive fault"] }),
    "FANA is critical; drive fault");
  assert.equal(compactLine({ state: "unreachable", error: "no answer" }), "no answer");
  assert.deepEqual(factsFor(server).map(([label]) => label), ["Power", "Hottest", "Fans", "BMC"]);
});

test("ask links carry a question for the hub agent", () => {
  const link = hubLink({ ask: askQuestion({ name: "x9", state: "attention", attention: ["FANA is critical"] }) });
  assert.match(link, /^\/hub\.html\?ask=/);
  assert.match(new URLSearchParams(link.split("?")[1]).get("ask"), /Look into x9: FANA is critical/);
  assert.match(askQuestion({ name: "x9", state: "unreachable" }), /can't the hub reach x9/);
});

// ---- console Overview list ----------------------------------------------------------------

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

test("the Overview list keeps polling through a hub outage and says when it is out of date", async () => {
  const ids = ["fleet-section", "fleet-list", "fleet-meta", "fleet-headline", "fleet-stale"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["fleet-stale"].hidden = true;
  const document = documentDouble(nodes, { body: { dataset: {} } });
  const timers = [];
  const statuses = [200, 502, 200];
  const requests = [];
  const fleet = { total: 1, counts: { ok: 1 }, servers: [{ name: "x9", state: "ok", power: "on" }] };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/servers.js"), "utf8"), {
    document,
    setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; },
    clearTimeout() {},
    fetch: async (url) => {
      requests.push(url);
      const status = statuses.shift();
      return { ok: status === 200, status, json: async () => (status === 200 ? fleet : {}) };
    },
  });
  await document.ready();
  await settle();
  assert.match(text(nodes["fleet-list"]), /x9/);
  assert.equal(nodes["fleet-stale"].hidden, true);

  await timers.shift().fn();  // the hub is restarting
  assert.equal(nodes["fleet-stale"].hidden, false);
  assert.equal(nodes["fleet-list"].dataset.stale, "true");
  assert.match(text(nodes["fleet-list"]), /x9/);  // the last known list stays
  assert.equal(timers.length, 1, "a retry is scheduled after the failure");
  assert.ok(timers[0].delay >= 15000);

  await timers.shift().fn();  // the hub answers again
  assert.deepEqual(requests, ["/hub/api/fleet", "/hub/api/fleet", "/hub/api/fleet"]);
  assert.equal(nodes["fleet-stale"].hidden, true);
  assert.equal(nodes["fleet-list"].dataset.stale, "false");
  assert.equal(timers.length, 1);
});

test("named console alerts follow selection and take priority over the rack cable", async () => {
  const ids = ["fleet-section", "fleet-list", "fleet-meta", "fleet-headline", "fleet-stale", "console-server"];
  const nodes = Object.fromEntries(ids.map(id => [id, element()]));
  const scene = element();
  const document = documentDouble(nodes, {body: {dataset: {}}, querySelector: () => scene});
  const location = {hash: "#console=x10"};
  const events = {};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/servers.js"), "utf8"), {
    document, location, consoleFleetBmc() {}, addEventListener(type, callback) { events[type] = callback; }
  });
  await document.ready();
  scene.listeners["rack:layout"]({detail: {racks: [{items: [{server: "x9", console: true}]}]}});
  const fleet = {total: 2, counts: {attention: 2}, servers: [
    {name: "x9", state: "attention", attention: ["Fan warning"]},
    {name: "x10", state: "attention", attention: ["Battery critical"]}],
    summary: {servers: {x10: "Older note"}}};
  document.dispatchEvent({type: "console:status", detail: {fleet}});
  const focus = nodes["console-server"];
  assert.match(text(focus), /Battery critical/);
  assert.doesNotMatch(text(focus), /Older note|Fan warning/);
  assert.doesNotMatch(text(nodes["fleet-list"]), /x10/);
  location.hash = "#console";
  events.hashchange();
  assert.match(text(focus), /Fan warning/);
  assert.doesNotMatch(text(focus), /Battery/);
  scene.listeners["rack:layout"]({detail: {racks: []}});
  assert.equal(focus.hidden, true);
  assert.equal(nodes["fleet-list"].children.length, 2);
  location.hash = "#console=x10";
  events.hashchange();
  document.dispatchEvent({type: "console:status", detail: {failed: {fleet: true}}});
  assert.equal(focus.hidden, true);
});

test("the selected card is first and appears only once, including after hash navigation", async () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/servers.html"), "utf8");
  const nodes = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m => [m[1], element()]));
  const document = documentDouble(nodes, {body: {dataset: {page: "servers"}}});
  const location = {hash: "#server-x10", search: ""};
  const events = {};
  const fleet = {total: 2, counts: {ok: 2}, servers: ["x9", "x10"].map(name => ({name, state: "ok"}))};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/servers.js"), "utf8"), {
    document, location, URLSearchParams, setTimeout() {}, clearTimeout() {},
    fetch: async () => ({ok: true, json: async () => fleet}),
    addEventListener(type, callback) { events[type] = callback; }
  });
  await document.ready();
  await settle();
  for (const [name, other] of [["x10", "x9"], ["x9", "x10"]]) {
    assert.equal(nodes["selected-card"].children[0]?.getAttribute("id"), "server-" + name);
    assert.deepEqual(nodes["server-grid"].children.map(card => card.getAttribute("id")), ["server-" + other]);
    location.hash = "#server-" + other;
    events.hashchange();
  }
});

// ---- overlapping loads of the Servers page ---------------------------------------------------

// The page with every fleet request held until answer(index, status, body).
async function overlappingLoads() {
  const { element, documentDouble, CustomEventDouble, settle } = require("./dom_double.cjs");
  const html = fs.readFileSync(path.join(__dirname, "../web/servers.html"), "utf8");
  const nodes = Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map((match) => [match[1], element()]));
  const document = documentDouble(nodes, { body: { dataset: { page: "servers" } },
    createTextNode: (value) => ({ textContent: value, children: [] }) });
  const location = { hash: "", search: "", pathname: "/servers.html", href: "" };
  const waiting = [];
  const timers = new Set();
  let nextTimer = 0;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/servers.js"), "utf8"), {
    document, location, URLSearchParams, CustomEvent: CustomEventDouble,
    setTimeout() { timers.add(++nextTimer); return nextTimer; }, clearTimeout(id) { timers.delete(id); },
    fetch: async (url) => {
      const [status, body] = url === "/hub/api/fleet"
        ? await new Promise((resolve) => waiting.push(resolve)) : [200, {}];
      return { ok: status === 200, status, json: async () => body };
    },
  });
  await document.ready();
  document.dispatchEvent(new CustomEventDouble("hardware:changed"));  // a second load while the first is open
  await settle();
  assert.equal(waiting.length, 2);
  return { nodes, location, timers,
    answer: async (index, status, body) => { waiting[index]([status, body]); await settle(); } };
}

const fleetWith = (state) => ({ total: 1, counts: { [state]: 1 }, poll_seconds: 120, agent: { provider: "off" },
  servers: [{ name: "x10", state }] });

test("an older fleet reply does not overwrite a newer one, and only one timer is left", async () => {
  const h = await overlappingLoads();
  await h.answer(1, 200, fleetWith("off"));
  await h.answer(0, 200, fleetWith("ok"));
  assert.equal(h.nodes["fleet-counts"].textContent, "1 server: 1 off");
  assert.equal(h.timers.size, 1);
});

test("a superseded load that answers first sets nothing; the newest keeps the polling going", async () => {
  const h = await overlappingLoads();
  await h.answer(0, 200, fleetWith("ok"));
  assert.equal(h.nodes["fleet-counts"].textContent, "");
  assert.equal(h.timers.size, 0);
  await h.answer(1, 200, fleetWith("off"));
  assert.equal(h.nodes["fleet-counts"].textContent, "1 server: 1 off");
  assert.equal(h.timers.size, 1);
});

test("a superseded load's error is not shown", async () => {
  const h = await overlappingLoads();
  await h.answer(1, 200, fleetWith("off"));
  await h.answer(0, 502, {});
  assert.equal(h.nodes["fleet-error"].textContent, "");
  assert.equal(h.timers.size, 1);
});

test("a signed-out answer redirects even when a newer load is under way", async () => {
  const h = await overlappingLoads();
  await h.answer(0, 401, {});
  assert.equal(h.location.href, "/login.html?next=%2Fservers.html");
});
