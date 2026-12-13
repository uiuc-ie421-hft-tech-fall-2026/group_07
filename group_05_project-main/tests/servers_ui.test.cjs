const test = require("node:test");
const assert = require("node:assert/strict");
const { toneFor, stateLabel, ago, countsLine, factsFor, compactLine, askQuestion, hubLink } = require("../web/servers.js");

test("server states map to tones and labels", () => {
  assert.equal(toneFor({ state: "unreachable" }), "fault");
  assert.equal(toneFor({ state: "attention", attention: ["FAN2 is warning"] }), "warn");
  assert.equal(toneFor({ state: "attention", attention: ["FANA is critical"] }), "fault");
  assert.equal(toneFor({ state: "ok" }), "ok");
  assert.equal(toneFor({ state: "off" }), "off");
  assert.equal(stateLabel({ state: "unknown", checking: true, checked: null }), "Checking…");
  assert.equal(stateLabel({ state: "attention", checking: true, checked: "t" }), "Needs attention");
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
