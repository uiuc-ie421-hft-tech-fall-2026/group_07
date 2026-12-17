const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { headline, metaLine, findingLine, sessionLine, canRetry, when } = require("../web/routine.js");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

const RUN = { id: "s1", trigger: "timer", finished: "2026-12-15T06:15:42Z", duration_s: 9.4, report: "2026-12-15T061533Z.json",
  summary: { servers: 1, findings: 2, new: 1, cleared: 1 } };

test("the headline says what the last check found", () => {
  assert.match(headline({ last_run: null, enabled: true }), /^No check has run yet\./);
  assert.match(headline({ last_run: null, enabled: false }), /turned off/);
  assert.equal(headline({ last_run: { summary: { servers: 3, findings: 0 } } }), "All 3 servers looked healthy at the last check.");
  assert.equal(headline({ last_run: RUN }), "2 findings, 1 new, 1 cleared since the check before on 1 server.");
});

test("the meta line names the time, who ran it and whether it is off", () => {
  assert.equal(when("2026-12-15T06:15:42Z"), "2026-12-15 06:15 UTC");
  assert.equal(metaLine({ last_run: RUN, enabled: true, schedule: "daily at 06:15" }),
    "Last check 2026-12-15 06:15 UTC (scheduled, 9.4 s) · runs daily at 06:15");
  assert.match(metaLine({ last_run: { ...RUN, trigger: "manual:bob" }, enabled: false }), /run by bob.*turned off/);
});

test("findings and proposals read as sentences", () => {
  assert.equal(findingLine({ text: "x9: FANA is critical", new: true }), "New: x9: FANA is critical");
  assert.match(findingLine({ text: "x9 is powered off", unconfirmed: true }), /not rechecked/);
  const session = { state: "awaiting_approval", server: "x9", proposal: { title: "Clear the BMC event log of x9" } };
  assert.equal(sessionLine(session), "Clear the BMC event log of x9: waiting for an admin's approval");
  assert.equal(sessionLine({ state: "done", server: "x9", detail: "x9's event log is 1% full after the clear." }),
    "Clear the event log of x9: cleared. x9's event log is 1% full after the clear.");
  assert.equal(canRetry({ state: "declined", server: "x9" }, { candidates: [{ server: "x9" }] }), true);
  assert.equal(canRetry({ state: "declined", server: "x9" }, { candidates: [] }), false);
  assert.equal(canRetry({ state: "done", server: "x9" }, { candidates: [{ server: "x9" }] }), false);
});

test("the Servers page card shows the check and gives admins the switch", async () => {
  const ids = ["routine-card", "routine-title", "routine-headline", "routine-findings", "routine-sessions", "routine-error", "routine-meta",
    "routine-run", "routine-report", "routine-enabled-field", "routine-enabled",
    "routine-clear-grant-field", "routine-clear-grant"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  const document = documentDouble(nodes);
  const requests = [];
  let status = {
    role: "admin", enabled: true, settings: { ROUTINE_CLEAR_GRANT: "0" },
    schedule: "daily at 06:15 hub time (kvm-routine.timer)", running: null, last_run: RUN,
    findings: [{ id: "x9:sel-full", severity: "warn", text: "x9: its BMC event log is 86% full", new: true }],
    sessions: [{ state: "awaiting_approval", server: "x9", conversation: "abc123def456",
      proposal: { title: "Clear the BMC event log of x9" } }],
    candidates: [{ server: "x9" }],
  };
  const timers = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/routine.js"), "utf8"), {
    document,
    setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; },
    clearTimeout() {},
    fetch: async (url, options) => {
      requests.push([url, (options && options.method) || "GET", options && options.body]);
      return { ok: true, status: 200, json: async () => status };
    },
  });
  await document.ready();
  await settle();
  assert.match(text(nodes["routine-headline"]), /2 findings, 1 new/);
  assert.match(text(nodes["routine-findings"]), /New: x9: its BMC event log is 86% full/);
  assert.match(text(nodes["routine-sessions"]), /waiting for an admin's approval \| .*Decide on the Hub page/);
  assert.equal(nodes["routine-sessions"].children[0].children[0].attributes.href, "/hub.html?conversation=abc123def456");
  assert.equal(nodes["routine-report"].attributes.href, "/hub/api/routine/reports/2026-12-15T061533Z.json");
  assert.equal(nodes["routine-enabled-field"].hidden, false);
  assert.equal(nodes["routine-enabled"].checked, true);
  assert.equal(nodes["routine-clear-grant-field"].hidden, false);
  assert.equal(nodes["routine-clear-grant"].checked, false);
  assert.equal(nodes["routine-run"].hidden, false);
  assert.equal(timers.at(-1).delay, 30000);

  await nodes["routine-enabled"].listeners.change({ target: { checked: false } });
  assert.deepEqual(requests.find(([url]) => url === "/hub/api/routine/settings"),
    ["/hub/api/routine/settings", "PUT", JSON.stringify({ ENABLED: "0" })]);
  await nodes["routine-clear-grant"].listeners.change({ target: { checked: true } });
  assert.ok(requests.some(([url, method, body]) => url === "/hub/api/routine/settings" &&
    method === "PUT" && body === JSON.stringify({ ROUTINE_CLEAR_GRANT: "1" })));

  status = { ...status, role: "viewer", running: { by: "bob" }, sessions: [] };
  await nodes["routine-run"].listeners.click();
  await settle();
  assert.ok(requests.some(([url, method]) => url === "/hub/api/routine/run" && method === "POST"));
  assert.equal(nodes["routine-run"].hidden, true);   // viewers cannot run it
  assert.equal(nodes["routine-enabled-field"].hidden, true);
  assert.equal(nodes["routine-clear-grant-field"].hidden, true);
  assert.equal(nodes["routine-card"].dataset.state, "running");
  assert.equal(timers.at(-1).delay, 2500);   // polls quickly while it runs
});
