const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { ROUTINE_STALE_S, headline, serverHeadline, metaLine, findingLine, sessionLine, sessionDetails,
  canRetry, isStale, reportState, when } = require("../web/routine.js");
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

// ---- OPS04: routine outcomes, empty/stale states, races and permissions ---------------------

function routinePage(options = {}) {
  const ids = ["routine-card", "routine-title", "routine-headline", "routine-findings", "routine-sessions", "routine-error",
    "routine-meta", "routine-run", "routine-report", "routine-enabled-field", "routine-enabled",
    "routine-clear-grant-field", "routine-clear-grant"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  const document = documentDouble(nodes);
  const timers = [];
  const waiting = [];
  const requests = [];
  const sandbox = {
    document,
    kvmServerFocus: options.focus || "",
    setTimeout(fn, delay) { timers.push({ fn, delay }); return timers.length; },
    clearTimeout() {},
    fetch: async (url, init) => {
      const method = (init && init.method) || "GET";
      requests.push([url, method, init && init.body]);
      if (options.routes && options.routes[method + " " + url]) return options.routes[method + " " + url]();
      if (url === "/hub/api/routine" && options.defer) {
        return new Promise((resolve, reject) => waiting.push({ url, method, resolve, reject }));
      }
      if (options.reply) return options.reply(url, method);
      return { ok: true, status: 200, json: async () => options.status };
    },
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/routine.js"), "utf8"), sandbox);
  return {
    nodes, document, timers, waiting, requests, sandbox,
    async start() { await document.ready(); await settle(); },
    async fireLastTimer() {
      const timer = timers.at(-1);
      timer.fn();
      await settle();
    },
    async resolveAt(index, body, status = 200) {
      waiting[index].resolve({ ok: status >= 200 && status < 300, status, json: async () => body });
      await settle();
      await settle();
    },
    async rejectAt(index, message, status) {
      if (status) {
        waiting[index].resolve({ ok: false, status, json: async () => ({ error: message }) });
      } else {
        waiting[index].reject(new Error(message));
      }
      await settle();
      await settle();
    },
  };
}

function findLinks(node) {
  return (node.children || []).filter((child) => child && String(child.className || "").includes("routine-link"));
}

test("stale timer is flagged when enabled and silent past threshold, never when disabled", async () => {
  const finishedEpoch = 1_800_000_000;
  const staleNowMs = (finishedEpoch + ROUTINE_STALE_S + 1) * 1000;
  const freshNowMs = (finishedEpoch + ROUTINE_STALE_S) * 1000;
  const base = { enabled: true, schedule: "daily", last_run: { ...RUN, finished_epoch: finishedEpoch,
    summary: { servers: 2, findings: 0 } }, reports: [RUN.report] };
  assert.equal(isStale(base, freshNowMs), false);
  assert.equal(isStale(base, staleNowMs), true);
  assert.equal(isStale({ ...base, enabled: false }, staleNowMs), false);
  assert.equal(isStale({ ...base, enabled: false, stale: true }, staleNowMs), false);
  assert.match(headline(base, staleNowMs), /All 2 servers looked healthy.*overdue/);
  assert.match(metaLine(base, staleNowMs), /overdue: timer may be stale/);
  assert.match(serverHeadline({ ...base, findings: [], cleared: [] }, "x9", staleNowMs), /overdue/);

  const oldEpoch = Math.floor(Date.now() / 1000) - ROUTINE_STALE_S - 60;
  const page = routinePage({ status: { ...base, last_run: { ...base.last_run, finished_epoch: oldEpoch },
    role: "viewer", findings: [{ id: "x9:power-off", server: "x9",
      severity: "warn", text: "x9 is powered off", unconfirmed: true }], sessions: [] } });
  await page.start();
  assert.equal(page.nodes["routine-card"].dataset.state, "warn");
  assert.match(page.nodes["routine-headline"].textContent, /overdue/);
  assert.match(page.nodes["routine-meta"].textContent, /overdue: timer may be stale/);
  assert.match(text(page.nodes["routine-findings"]), /not rechecked/);
});

test("missing report is distinct from a completed zero-finding report", async () => {
  const noRun = { enabled: true, last_run: null, findings: [], sessions: [] };
  assert.equal(reportState(noRun), "none");
  assert.match(headline(noRun), /^No check has run yet/);

  const missingNull = { enabled: true, last_run: { ...RUN, report: null, summary: { servers: 2, findings: 0 } }, findings: [] };
  assert.equal(reportState(missingNull), "missing");
  assert.match(headline(missingNull), /report is missing/);
  assert.match(metaLine(missingNull), /report missing/);
  assert.match(serverHeadline(missingNull, "x9"), /report is missing for x9/);

  const missingFromList = { enabled: true, last_run: { ...RUN, summary: { servers: 2, findings: 0 } },
    reports: ["2026-12-14T061533Z.json"], findings: [] };
  assert.equal(reportState(missingFromList), "missing");

  const emptyFleet = { enabled: true, last_run: { ...RUN, summary: { servers: 0, findings: 0 } },
    reports: [RUN.report], findings: [] };
  assert.equal(reportState(emptyFleet), "empty_fleet");
  assert.equal(headline(emptyFleet), "No servers were checked at the last run.");

  const zeroFindings = { enabled: true, role: "viewer", last_run: { ...RUN, summary: { servers: 2, findings: 0 } },
    reports: [RUN.report], findings: [], sessions: [] };
  assert.equal(reportState(zeroFindings), "ok");
  assert.equal(headline(zeroFindings), "All 2 servers looked healthy at the last check.");

  const pageOk = routinePage({ status: zeroFindings });
  await pageOk.start();
  assert.equal(pageOk.nodes["routine-card"].dataset.state, "ok");
  assert.equal(pageOk.nodes["routine-report"].hidden, false);

  const pageMissing = routinePage({ status: { ...missingFromList, role: "viewer", sessions: [] } });
  await pageMissing.start();
  assert.equal(pageMissing.nodes["routine-card"].dataset.state, "warn");
  assert.equal(pageMissing.nodes["routine-report"].hidden, true);
  assert.equal(pageMissing.nodes["routine-report"].attributes.href, undefined);
  assert.match(pageMissing.nodes["routine-headline"].textContent, /report is missing/);
});

test("archive-only, pending, declined, blocked and cleared states stay independent and target-scoped", async () => {
  const archivedOnly = {
    role: "operator", enabled: true, last_run: RUN, reports: [RUN.report], findings: [], sessions: [],
    candidates: [
      { id: "sel-x9-1", server: "x9", archive: { complete: true, events: 430 } },
      { id: "sel-x10-1", server: "x10", archive: { complete: false, events: 500 } },
      { id: "sel-x11-1", server: "x11", archive: { error: "disk full", events: 0, complete: false } },
    ],
  };
  const archPage = routinePage({ status: archivedOnly });
  await archPage.start();
  assert.equal(archPage.nodes["routine-sessions"].children.length, 3);
  const [x9Row, x10Row, x11Row] = archPage.nodes["routine-sessions"].children;
  assert.equal(x9Row.attributes["data-state"], "archived");
  assert.equal(x9Row.attributes["data-archive"], "saved");
  assert.equal(x9Row.attributes["data-decision"], "none");
  assert.equal(x9Row.attributes["data-postcondition"], "not_cleared");
  assert.equal(x9Row.attributes["data-server"], "x9");
  assert.equal(x9Row.attributes["data-report"], RUN.report);
  assert.equal(x9Row.attributes["data-row-key"], "x9:sel-x9-1");
  assert.match(x9Row.textContent, /archive saved \(430 events\).*not cleared/);
  assert.equal(findLinks(x9Row).length, 0);
  assert.equal(x10Row.attributes["data-archive"], "incomplete");
  assert.equal(x11Row.attributes["data-archive"], "failed");
  assert.equal(x11Row.attributes["data-postcondition"], "not_cleared");

  const declined = {
    id: "s-dec", server: "x9", candidate: "sel-x9-1", state: "declined", conversation: "c1",
    proposal: { title: "Clear the BMC event log of x9" },
    evidence: { archive: { complete: true, events: 430 } },
    approval: { decision: "declined", by: "alice" },
    detail: "alice declined; nothing was done.",
  };
  const blocked = {
    id: "s-blk", server: "x9", candidate: "sel-x9-2", state: "blocked",
    proposal: { title: "Clear the BMC event log of x9" },
    evidence: { archive: { complete: true, events: 430 } },
    detail: "A clear would be proposed, but ACCESS=control.",
  };
  const cleared = {
    id: "s-ok", server: "x10", candidate: "sel-x10-2", state: "done",
    proposal: { title: "Clear the BMC event log" },   // omits server; UI must still bind x10
    pre_clear_archive: { complete: true, events: 420 },
    approval: { decision: "approved", by: "carol" },
    verify: { percent_used: 0 },
    detail: "x10's event log is 0% full after the clear.",
  };
  assert.deepEqual(sessionDetails(declined), {
    archive: "saved", archiveText: "archive saved (430 events)",
    decision: "declined", decisionText: "declined by alice",
    postcondition: "not_cleared", postText: "not cleared", hasStructured: true,
  });
  assert.match(sessionLine(declined), /archive saved \(430 events\); decision: declined by alice; not cleared/);
  assert.match(sessionLine(blocked), /archive saved \(430 events\); decision: blocked; not proposed; not cleared/);
  assert.match(sessionLine(cleared), /^x10: Clear the BMC event log.*\[archive saved \(420 events\); decision: approved by carol; cleared \(0% full\)\]$/);
  assert.equal(sessionDetails({ ...cleared, verify: { error: "timeout" } }).postcondition, "unverified");

  const focusedPage = routinePage({
    focus: "x10",
    status: {
      role: "viewer", enabled: true, last_run: RUN, reports: [RUN.report],
      findings: [
        { id: "x9:sel-full", server: "x9", severity: "warn", text: "x9: SEL full" },
        { id: "x10:power-off", server: "x10", severity: "warn", text: "x10 is powered off", unconfirmed: true },
      ],
      sessions: [declined, cleared],
      candidates: [{ id: "sel-x9-1", server: "x9", archive: { complete: true, events: 430 } }],
    },
  });
  await focusedPage.start();
  assert.equal(focusedPage.nodes["routine-findings"].children.length, 1);
  assert.equal(focusedPage.nodes["routine-findings"].children[0].attributes["data-server"], "x10");
  assert.equal(focusedPage.nodes["routine-findings"].children[0].attributes["data-unconfirmed"], "true");
  assert.equal(focusedPage.nodes["routine-sessions"].children.length, 1);
  assert.equal(focusedPage.nodes["routine-sessions"].children[0].attributes["data-server"], "x10");
  assert.equal(focusedPage.nodes["routine-sessions"].children[0].attributes["data-postcondition"], "cleared");
});

test("pending action controls stay hidden for unauthorized users", async () => {
  const pending = {
    id: "s-pend", server: "x9", candidate: "sel-x9-1", state: "awaiting_approval", conversation: "abc123def456",
    proposal: { title: "Clear the BMC event log of x9" },
    evidence: { archive: { complete: true, events: 430 } },
  };
  for (const role of ["viewer", "", undefined]) {
    const page = routinePage({ status: { role, enabled: true, last_run: RUN, reports: [RUN.report],
      findings: [], sessions: [pending], candidates: [{ id: "sel-x9-1", server: "x9" }] } });
    await page.start();
    const row = page.nodes["routine-sessions"].children[0];
    assert.equal(row.attributes["data-state"], "awaiting_approval");
    assert.equal(row.attributes["data-decision"], "pending");
    assert.equal(row.attributes["data-postcondition"], "not_cleared");
    assert.equal(findLinks(row).length, 0);
    assert.equal(page.nodes["routine-run"].hidden, true);
    assert.equal(page.nodes["routine-enabled-field"].hidden, true);
    assert.equal(page.nodes["routine-clear-grant-field"].hidden, true);
  }
});

test("a newer declined response resolved before an older pending response never restores pending controls", async () => {
  const pending = {
    role: "admin", enabled: true, last_run: RUN, reports: [RUN.report], findings: [],
    sessions: [{ id: "s1", server: "x9", candidate: "sel-x9-1", state: "awaiting_approval",
      conversation: "abc123def456", proposal: { title: "Clear the BMC event log of x9" },
      evidence: { archive: { complete: true, events: 430 } } }],
    candidates: [{ id: "sel-x9-1", server: "x9" }],
  };
  const declined = {
    ...pending,
    sessions: [{ id: "s1", server: "x9", candidate: "sel-x9-1", state: "declined",
      conversation: "abc123def456", proposal: { title: "Clear the BMC event log of x9" },
      evidence: { archive: { complete: true, events: 430 } },
      approval: { decision: "declined", by: "alice" }, detail: "alice declined; nothing was done." }],
    candidates: [],
  };
  const page = routinePage({
    defer: true,
    routes: {
      "POST /hub/api/routine/run": () => ({ ok: true, status: 202, json: async () => ({ started: true }) }),
    },
  });
  const initPromise = page.document.ready();
  await settle();
  assert.equal(page.waiting.length, 1);

  await page.nodes["routine-run"].listeners.click();   // second GET supersedes the first
  await settle();
  assert.equal(page.waiting.length, 2);

  await page.resolveAt(1, declined);   // newer declined resolves first
  assert.equal(page.nodes["routine-sessions"].children[0].attributes["data-state"], "declined");
  assert.equal(findLinks(page.nodes["routine-sessions"].children[0]).length, 0);

  await page.resolveAt(0, pending);    // older pending arrives late and must be dropped
  await initPromise;
  const row = page.nodes["routine-sessions"].children[0];
  assert.equal(row.attributes["data-state"], "declined");
  assert.equal(row.attributes["data-decision"], "declined");
  assert.equal(row.attributes["data-postcondition"], "not_cleared");
  assert.equal(findLinks(row).length, 0);
});

test("failed API responses keep prior findings, preserve errors and hide controls on 401/403", async () => {
  const initial = {
    role: "admin", enabled: true, last_run: RUN, reports: [RUN.report],
    findings: [{ id: "x9:sel-full", server: "x9", severity: "warn", text: "x9: SEL full" }],
    sessions: [{ id: "s1", server: "x9", state: "awaiting_approval", conversation: "abc123def456",
      proposal: { title: "Clear the BMC event log of x9" } }],
    candidates: [{ server: "x9" }],
  };
  let nextMode = "ok";
  const page = routinePage({
    reply: () => {
      if (nextMode === "502") return { ok: false, status: 502, json: async () => ({ error: "hub restarting" }) };
      if (nextMode === "403") return { ok: false, status: 403, json: async () => ({ error: "forbidden" }) };
      if (nextMode === "manual_fail") {
        return { ok: true, status: 200, json: async () => ({ ...initial,
          last_manual: { by: "bob", status: "failed", detail: "BMC timeout" } }) };
      }
      return { ok: true, status: 200, json: async () => initial };
    },
    routes: {
      "POST /hub/api/routine/run": () => ({ ok: false, status: 409, json: async () => ({ error: "a sweep is already running" }) }),
    },
  });
  await page.start();
  assert.equal(page.nodes["routine-findings"].children.length, 1);

  // A failed POST /routine/run error stays visible after the follow-up GET succeeds.
  await page.nodes["routine-run"].listeners.click();
  await settle();
  await settle();
  assert.equal(page.nodes["routine-error"].hidden, false);
  assert.match(page.nodes["routine-error"].textContent, /already running/);

  // A last_manual failure is not cleared by the load() that rendered it.
  nextMode = "manual_fail";
  await page.fireLastTimer();
  assert.equal(page.nodes["routine-error"].hidden, false);
  assert.match(page.nodes["routine-error"].textContent, /bob did not finish: BMC timeout/);

  // 502 keeps prior findings visible and reports the HTTP status clearly.
  nextMode = "502";
  await page.fireLastTimer();
  assert.equal(page.nodes["routine-findings"].children.length, 1);
  assert.match(page.nodes["routine-error"].textContent, /hub restarting \(HTTP 502\)/);
  assert.equal(page.timers.at(-1).delay, 60000);

  // 403 hides action controls and strips pending links.
  nextMode = "403";
  await page.fireLastTimer();
  assert.equal(page.nodes["routine-run"].hidden, true);
  assert.equal(page.nodes["routine-enabled-field"].hidden, true);
  assert.equal(page.nodes["routine-clear-grant-field"].hidden, true);
  assert.equal(findLinks(page.nodes["routine-sessions"].children[0]).length, 0);
  assert.match(page.nodes["routine-error"].textContent, /forbidden \(HTTP 403\)/);
});
