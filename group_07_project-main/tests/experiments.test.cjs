// Fixture-driven rendering tests for the experiments page (EXP04, issue #49): one experiment in
// each state, before any wiring. The honesty rules are the point: inconclusive never reads as a
// failure, parked experiments say exactly what failed, and approvals are pointed at the Hub page
// rather than duplicated here.
const test = require("node:test");
const assert = require("node:assert/strict");
const { stateLabel, stateTone, verdictTone, verdictLabel, metricLabel, verdictRows, summaryLine,
  progressLine, pendingLine, changeLine, attemptLine, decisionLine, createPayload, canAct } =
  require("../web/experiments.js");

function experiment(overrides) {
  return Object.assign({
    id: "xabc1234", server: "x9", workload: "cpu-burn/1", image: "alpine-bench",
    runs_per_arm: 2, state: "proposed", created_by: "alice",
    machine: { board: "X9DRi-LN4+", host: "10.0.0.9" },
    change: { kind: "manual", description: "CPU target 70 -> 65 C" },
    arms: { baseline: [], batch: [] }, attempts: [], pending: null,
    comparison: null, summary: null, problems: null, decision: null, detail: null,
  }, overrides || {});
}

test("states read naturally and inconclusive is never a failure tone", () => {
  assert.equal(stateLabel("collecting-baseline"), "Measuring the baseline");
  assert.equal(stateLabel("awaiting-decision"), "Waiting for the decision");
  assert.equal(stateTone("kept"), "ok");
  assert.equal(stateTone("reverted"), "fault");
  assert.equal(stateTone("abandoned"), "fault");
  assert.equal(stateTone("inconclusive"), "");   // an outcome, not a failure
  assert.equal(stateTone("proposed"), "warn");
  assert.equal(verdictTone("inconclusive"), "");
  assert.equal(verdictTone("no-data"), "");
  assert.equal(verdictTone("improvement"), "ok");
  assert.equal(verdictTone("regression"), "fault");
  assert.equal(verdictLabel("no-data"), "No data");
});

test("proposed: the first boot waits for an approval pointed at the Hub page", () => {
  const exp = experiment({
    pending: { kind: "boot", arm: "baseline", run: 1, stage: "awaiting_approval" },
  });
  assert.match(progressLine(exp), /Baseline run 1 of 2 is being proposed/);
  assert.match(pendingLine(exp), /baseline run 1 waits for a person's approval on the Hub page/);
  assert.equal(decisionLine(exp), "");
});

test("collecting-baseline in-flight: the person still starts the runner", () => {
  const exp = experiment({
    state: "collecting-baseline",
    arms: { baseline: [{ outcome: "completed", phases: {} }], batch: [] },
    pending: { kind: "boot", arm: "baseline", run: 2, stage: "in-flight" },
  });
  assert.match(progressLine(exp), /Baseline arm: 1 of 2 run\(s\) measured/);
  assert.match(pendingLine(exp), /baseline run 2 is booted; waiting for its bench report/);
  assert.match(pendingLine(exp), /a person starts the runner at the console/);
});

test("awaiting-change: the confirmation is the person's record, on the Hub page", () => {
  const exp = experiment({
    state: "awaiting-change",
    pending: { kind: "change", stage: "awaiting_approval" },
  });
  assert.match(pendingLine(exp), /change confirmation waits for a person on the Hub page/);
  assert.match(pendingLine(exp), /records that the change is in effect/);
});

test("a parked experiment says only a person's retry continues it", () => {
  const exp = experiment({ awaiting_person: true, detail: "the bench report never arrived" });
  assert.match(pendingLine(exp), /Parked after a failure/);
  assert.match(pendingLine(exp), /only a person's retry or abandon/);
});

test("awaiting-decision waits for the person, not the machinery", () => {
  const exp = experiment({ state: "awaiting-decision" });
  assert.match(progressLine(exp), /comparison is ready/);
  assert.match(pendingLine(exp), /decide keep, revert or inconclusive/);
});

test("verdict rows carry both arms' numbers, the floor and no bare words", () => {
  const comparison = {
    phases: {
      load: [
        { family: "temperature", entity: "cpu", phase: "load",
          baseline: { runs: 2, median: 71.5, spread: 1.5 }, batch: { runs: 2, median: 64.0, spread: 1.0 },
          delta: -7.5, floor: 2.0, verdict: "improvement" },
        { family: "throughput", entity: null, phase: "load",
          baseline: { runs: 2, median: 20.5, spread: 0.4 }, batch: { runs: 2, median: 20.3, spread: 0.3 },
          delta: -0.2, floor: 0.62, verdict: "inconclusive" },
        { family: "fan_rpm", entity: "fan1", phase: "load",
          baseline: { runs: 1, median: 2400, spread: null }, batch: { runs: 0, median: null, spread: null },
          verdict: "no-data" },
      ],
    },
  };
  const rows = verdictRows(comparison);
  assert.equal(rows.length, 3);
  assert.equal(rows[0].phaseLabel, "Under load");
  assert.equal(rows[0].metric, "Temperature (cpu)");
  assert.match(rows[0].baseline, /71.5 °C/);
  assert.match(rows[0].baseline, /spread 1.5 °C/);
  assert.match(rows[0].baseline, /2 runs/);
  assert.equal(rows[0].delta, "-7.5 °C");
  assert.equal(rows[0].verdictLabel, "Improvement");
  assert.equal(rows[1].verdictLabel, "Inconclusive");
  assert.equal(rows[1].tone, "");   // inconclusive carries no blame color
  assert.equal(rows[2].batch, "—");
  assert.equal(rows[2].verdictLabel, "No data");
});

test("the summary counts every verdict kind and warns about validation problems", () => {
  const exp = experiment({
    state: "awaiting-decision",
    summary: { improvements: 1, regressions: 0, inconclusive: 2, no_data: 1, result: "clean-improvement" },
    problems: [],
  });
  assert.match(summaryLine(exp), /a clean improvement/);
  assert.match(summaryLine(exp), /1 improvement\(s\), 0 regression\(s\), 2 inconclusive, 1 without data/);
  const troubled = Object.assign({}, exp, { problems: ["the batch arm's machine differs"] });
  assert.match(summaryLine(troubled), /validation problems — read them before acting/);
});

test("final states explain themselves honestly", () => {
  assert.match(decisionLine(experiment({ state: "kept", decision: { by: "alice" } })),
    /Recorded as kept by alice/);
  const reverted = decisionLine(experiment({ state: "reverted", decision: { by: "alice" } }));
  assert.match(reverted, /Recorded as reverted/);
  assert.match(reverted, /not proof the rollback happened/);
  const inconclusive = decisionLine(experiment({ state: "inconclusive", decision: { by: "alice" } }));
  assert.match(inconclusive, /did not separate the change from the noise/);
  assert.match(inconclusive, /More runs per arm/);
  assert.match(decisionLine(experiment({ state: "abandoned", detail: "machine swapped" })), /machine swapped/);
});

test("attempt history lines keep outcome and reason", () => {
  assert.equal(attemptLine({ arm: "baseline", index: 1, outcome: "report_missing",
    reason: "the bench report never arrived within 1920 s" }),
    "baseline run 1: Report missing — the bench report never arrived within 1920 s");
  assert.equal(attemptLine({ outcome: "expired", reason: "nobody decided" }), "Expired — nobody decided");
});

test("the change description covers every kind", () => {
  assert.equal(changeLine({ kind: "none" }),
    "No change — a no-op experiment measuring run-to-run variance.");
  assert.equal(changeLine({ kind: "manual", description: "CPU target 65" }), "CPU target 65");
  assert.equal(changeLine({ kind: "bios-plan", plan: "p123", description: "power profile" }),
    "BIOS plan p123 — power profile");
  assert.equal(changeLine({ kind: "thermal-plan", plan: "t9" }), "Fan tuning plan t9");
});

test("the create payload carries only what the form has", () => {
  const payload = createPayload({
    server: " x9 ", workload: "cpu-burn/1", image: "alpine-bench", runs_per_arm: "2",
    target_id: " ", note: "", change_kind: "bios-plan", change_plan: "p1", change_description: "d",
  });
  assert.equal(payload.server, "x9");
  assert.equal(payload.runs_per_arm, 2);
  assert.equal(payload.target_id, undefined);
  assert.equal(payload.note, undefined);
  assert.deepEqual(payload.change, { kind: "bios-plan", plan: "p1", description: "d" });
  const manual = createPayload({ server: "x9", workload: "w", image: "i", change_kind: "manual",
    change_description: " fan curve " });
  assert.deepEqual(manual.change, { kind: "manual", description: "fan curve" });
});

test("metric labels and role gating", () => {
  assert.equal(metricLabel("fan_duty", "zone 0"), "Fan duty (zone 0)");
  assert.equal(metricLabel("power_w", null), "Power draw");
  assert.equal(canAct("operator"), true);
  assert.equal(canAct("admin"), true);
  assert.equal(canAct("viewer"), false);
});

// ---- the page wiring against the DOM double --------------------------------------------------

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");

function measuredExperiment(state) {
  return {
    id: "xabc1234", server: "x9", workload: "cpu-burn/1", image: "alpine-bench", runs_per_arm: 2,
    state: state || "awaiting-decision", created_by: "alice",
    machine: { board: "X9DRi-LN4+", host: "10.0.0.9" },
    change: { kind: "manual", description: "CPU target 70 -> 65" },
    arms: {
      baseline: [{ outcome: "completed", phases: { settle: [1, 2], load: [2, 3] }, clock: {} }],
      batch: [{ outcome: "completed", phases: { settle: [1, 2], load: [2, 3] }, clock: {} }],
    },
    attempts: [{ arm: "baseline", index: 1, outcome: "report_missing", reason: "the bench report never arrived" }],
    pending: null, detail: "The comparison is ready: clean-improvement. Decide keep, revert or inconclusive.",
    comparison: {
      phases: {
        load: [
          { family: "temperature", entity: "cpu", phase: "load",
            baseline: { runs: 2, median: 71.5, spread: 1.5 }, batch: { runs: 2, median: 64, spread: 1 },
            delta: -7.5, floor: 2, verdict: "improvement" },
        ],
      },
      dropped: { baseline: 0, batch: 0 },
    },
    summary: { improvements: 1, regressions: 0, inconclusive: 0, no_data: 0, result: "clean-improvement" },
    problems: [], decision: null,
  };
}

async function page(payload, role) {
  const ids = ["experiments-list", "experiments-error", "experiment-detail", "experiment-propose",
    "exp-server", "exp-workload", "exp-image", "exp-runs", "exp-target", "exp-note",
    "exp-change-kind", "exp-change-plan", "exp-change-plan-row", "exp-change-description", "exp-propose"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["experiment-detail"].hidden = true;
  nodes["exp-change-plan-row"].hidden = true;
  const document = documentDouble(nodes, { body: { dataset: {} } });
  const requests = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/experiments.js"), "utf8"), {
    document,
    fetch: async (url) => {
      requests.push(url);
      const body = url.endsWith("/xabc1234") ? { experiment: payload } :
        { experiments: [payload], role: role || "operator", watches: { target: "x9", board: "X9DRi-LN4+" } };
      return { ok: true, status: 200, json: async () => body };
    },
    setInterval() {},
  });
  await document.ready();
  await settle();
  return { nodes, requests, document };
}

test("the detail view renders the verdict table with its numbers and the attempt history", async () => {
  const { nodes, requests } = await page(measuredExperiment());
  // Select the experiment from the list, then read the detail.
  const list = nodes["experiments-list"];
  assert.match(text(list), /xabc1234/);
  assert.match(text(list), /Waiting for the decision/);
  const card = list.children[0];
  const title = card.children[0].children[0];
  await title.listeners.click();
  await settle();
  const detail = text(nodes["experiment-detail"]);
  assert.match(detail, /The comparison is a clean improvement/);
  assert.match(detail, /Temperature \(cpu\)/);
  assert.match(detail, /71.5 °C/);
  assert.match(detail, /64 °C/);
  assert.match(detail, /-7.5 °C/);
  assert.match(detail, /Noise floor/);
  assert.match(detail, /Improvement/);
  assert.match(detail, /Report missing — the bench report never arrived/);
  assert.match(detail, /partial evidence, never measurements/);
  assert.ok(requests.some((url) => url === "/hub/api/experiments/xabc1234"));
});

test("the decision buttons post through the experiment endpoint, operator only", async () => {
  const { nodes } = await page(measuredExperiment());
  const list = nodes["experiments-list"];
  await list.children[0].children[0].children[0].listeners.click();
  await settle();
  const detail = nodes["experiment-detail"];
  const labels = [];
  const find = (node) => {
    if (node.tag === "button" && node.textContent) labels.push(node.textContent);
    for (const child of node.children || []) find(child);
  };
  find(detail);
  assert.ok(labels.includes("Keep the change"));
  assert.ok(labels.includes("Revert"));
  assert.ok(labels.includes("Inconclusive"));
  // The revert control says it is a record, not the rollback itself.
  const findTitle = (node, out) => {
    if (node.tag === "button" && node.textContent === "Revert") out.push(node.title);
    for (const child of node.children || []) findTitle(child, out);
  };
  const titles = [];
  findTitle(detail, titles);
  assert.match(titles[0] || "", /the rollback itself is the change's own machinery/);
});

test("a viewer reads the verdicts but gets no decision buttons", async () => {
  const { nodes } = await page(measuredExperiment(), "viewer");
  const list = nodes["experiments-list"];
  await list.children[0].children[0].children[0].listeners.click();
  await settle();
  const detail = text(nodes["experiment-detail"]);
  assert.match(detail, /operator action; you are signed in as viewer/);
  assert.doesNotMatch(detail, /Keep the change/);
  // Reading stays complete for a viewer: the numbers are all there.
  assert.match(detail, /71.5 °C/);
});

test("the watched server prefills the propose form", async () => {
  const { nodes } = await page(measuredExperiment("proposed"));
  assert.equal(nodes["exp-server"].value, "x9");
});

test("a viewer's propose button is disabled with the reason", async () => {
  const { nodes } = await page(measuredExperiment("proposed"), "viewer");
  assert.equal(nodes["exp-propose"].disabled, true);
  assert.match(nodes["exp-propose"].title, /operator action/);
});

test("an operator's propose button is enabled", async () => {
  const { nodes } = await page(measuredExperiment("proposed"), "operator");
  assert.equal(nodes["exp-propose"].disabled, false);
});

// ---- replies that arrive after the person has moved on --------------------------------------

// Two experiments; requests whose URL is in `held` wait for release(url, ok).
async function twoExperiments() {
  const nodes = { "experiments-list": element(), "experiments-error": element(), "experiment-detail": element() };
  // As in a browser, assigning textContent removes the children.
  for (const node of Object.values(nodes)) {
    let own = "";
    Object.defineProperty(node, "textContent", { get: () => own, set: (value) => { own = String(value); node.children = []; } });
  }
  const a = { ...measuredExperiment(), id: "xaaa" };
  const b = { ...measuredExperiment(), id: "xbbb", server: "x10" };
  const held = new Set();
  const waiting = {};
  const document = documentDouble(nodes);
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/experiments.js"), "utf8"), {
    document, setInterval() {},
    fetch: async (url) => {
      const name = url.replace("/hub/api/experiments", "");
      const ok = held.has(name) ? await new Promise((resolve) => { waiting[name] = resolve; }) : true;
      const body = !ok ? { error: "the hub refused" } : name.startsWith("/xaaa") ? { experiment: a }
        : name.startsWith("/xbbb") ? { experiment: b } : { experiments: [a, b], role: "operator" };
      return { ok, status: ok ? 200 : 502, json: async () => body };
    },
  });
  await document.ready();
  await settle();
  const click = async (index) => {
    nodes["experiments-list"].children[index].children[0].children[0].listeners.click();
    await settle();
  };
  const press = async (label) => {
    const search = (node) => node.tag === "button" && node.textContent === label ? node
      : (node.children || []).map(search).find(Boolean);
    search(nodes["experiment-detail"]).listeners.click();
    await settle();
  };
  const release = async (name, ok) => { held.delete(name); waiting[name](ok); await settle(); };
  return { held, click, press, release, detail: () => text(nodes["experiment-detail"]),
    error: () => nodes["experiments-error"].textContent };
}

test("a late reply for the earlier experiment does not replace the one clicked last", async () => {
  const h = await twoExperiments();
  h.held.add("/xaaa");
  await h.click(0);
  await h.click(1);
  await h.release("/xaaa", true);
  assert.match(h.detail(), /xbbb — x10/);
  assert.doesNotMatch(h.detail(), /xaaa/);
});

test("a late error for the earlier experiment is not shown over the one clicked last", async () => {
  const h = await twoExperiments();
  h.held.add("/xaaa");
  await h.click(0);
  await h.click(1);
  await h.release("/xaaa", false);
  assert.equal(h.error(), "");
});

test("a decision that finishes after another experiment was opened leaves that one on screen", async () => {
  const h = await twoExperiments();
  await h.click(0);
  h.held.add("/xaaa/decide");
  await h.press("Keep the change");
  await h.click(1);
  await h.release("/xaaa/decide", true);
  assert.match(h.detail(), /xbbb — x10/);
  assert.doesNotMatch(h.detail(), /xaaa/);
});

test("a failed action names its experiment once another one is open", async () => {
  const h = await twoExperiments();
  await h.click(0);
  h.held.add("/xaaa/decide");
  await h.press("Revert");
  await h.click(1);
  await h.release("/xaaa/decide", false);
  assert.match(h.detail(), /xbbb — x10/);
  assert.equal(h.error(), "xaaa: the hub refused");
});
