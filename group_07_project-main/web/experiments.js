// The experiments page (experiments.html): propose a measurement experiment, watch its runs,
// read the per-metric verdicts with their numbers, and take the keep/revert/inconclusive
// decision. Data from kvm-hub's /hub/api/experiments (services/kvm-hub/experiment_orchestrator.py).
//
// The honesty rules of the loop show up in the rendering: inconclusive is an outcome, never a
// failure; a parked experiment says exactly what failed and that only a person's retry un-parks
// it; approvals for machine-touching steps happen on the Hub page, not here — this page points
// there rather than duplicating the approval machinery.
(function (root) {
  "use strict";

  const STATE_LABELS = {
    proposed: "Proposed",
    "collecting-baseline": "Measuring the baseline",
    "awaiting-change": "Waiting for the change",
    "collecting-batch": "Measuring with the change",
    comparing: "Comparing",
    "awaiting-decision": "Waiting for the decision",
    kept: "Kept",
    reverted: "Reverted",
    inconclusive: "Inconclusive",
    abandoned: "Abandoned",
  };
  const FINAL_STATES = ["kept", "reverted", "inconclusive", "abandoned"];
  const VERDICT_LABELS = {
    improvement: "Improvement", regression: "Regression", inconclusive: "Inconclusive", "no-data": "No data",
  };
  const RESULT_LABELS = {
    "clean-improvement": "a clean improvement", "clean-regression": "a clean regression",
    "trade-off": "a trade-off", inconclusive: "inconclusive",
  };
  const FAMILY_LABELS = {
    throughput: "Throughput", fan_duty: "Fan duty", fan_rpm: "Fan speed", power_w: "Power draw",
    temperature: "Temperature", temp_max: "Hottest temperature", temp_pressure: "Thermal pressure",
  };
  const FAMILY_UNITS = {
    throughput: "units/s", fan_duty: "%", fan_rpm: "RPM", power_w: "W",
    temperature: "°C", temp_max: "°C", temp_pressure: "",
  };
  const PHASE_LABELS = { settle: "Idle settle", load: "Under load", recovery: "Recovery" };

  function stateLabel(state) { return STATE_LABELS[state] || String(state || "?"); }

  function stateTone(state) {
    if (state === "kept") return "ok";
    if (state === "reverted" || state === "abandoned") return "fault";
    // Inconclusive is a legitimate outcome of a measurement, never a failure: neutral.
    if (state === "inconclusive") return "";
    if (FINAL_STATES.includes(state)) return "";
    return "warn";
  }

  function verdictTone(verdict) {
    if (verdict === "improvement") return "ok";
    if (verdict === "regression") return "fault";
    return "";   // inconclusive and no-data carry no blame color
  }

  function verdictLabel(verdict) { return VERDICT_LABELS[verdict] || String(verdict || "?"); }

  function phaseLabel(kind) { return PHASE_LABELS[kind] || String(kind || "?"); }

  function metricLabel(family, entity) {
    const base = FAMILY_LABELS[family] || String(family || "?").replace(/_/g, " ");
    return entity ? base + " (" + entity + ")" : base;
  }

  function metricUnit(family) { return FAMILY_UNITS[family] || ""; }

  function numberLabel(value, unit) {
    if (value === null || value === undefined) return "—";
    const rounded = Math.abs(value) >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
    return String(rounded) + (unit ? " " + unit : "");
  }

  // One arm median cell: median plus, when there are several runs, the spread and count — the
  // noise a reader must see to judge the verdict themselves.
  function armLabel(arm, unit) {
    if (!arm || arm.median === null || arm.median === undefined) return "—";
    let text = numberLabel(arm.median, unit);
    const extras = [];
    if (arm.spread !== null && arm.spread !== undefined) extras.push("spread " + numberLabel(arm.spread, unit));
    if (arm.runs) extras.push(arm.runs + (arm.runs === 1 ? " run" : " runs"));
    return extras.length ? text + " (" + extras.join(", ") + ")" : text;
  }

  // The comparison as flat rows for the verdict table, phase by phase. Every row keeps both
  // arms' numbers and the noise floor — a bare verdict word is never enough.
  function verdictRows(comparison) {
    const rows = [];
    for (const kind of Object.keys((comparison && comparison.phases) || {})) {
      for (const row of comparison.phases[kind]) {
        const unit = metricUnit(row.family);
        rows.push({
          phase: kind,
          phaseLabel: phaseLabel(kind),
          metric: metricLabel(row.family, row.entity),
          baseline: armLabel(row.baseline, unit),
          batch: armLabel(row.batch, unit),
          delta: row.delta === null || row.delta === undefined ? "—" :
            (row.delta > 0 ? "+" : "") + numberLabel(row.delta, unit),
          floor: row.floor === null || row.floor === undefined ? "—" : numberLabel(row.floor, unit),
          verdict: row.verdict,
          verdictLabel: verdictLabel(row.verdict),
          tone: verdictTone(row.verdict),
        });
      }
    }
    return rows;
  }

  function summaryLine(experiment) {
    const summary = experiment && experiment.summary;
    if (!summary) return "";
    const result = RESULT_LABELS[summary.result] || String(summary.result || "?");
    let line = "The comparison is " + result + ": " +
      summary.improvements + " improvement(s), " + summary.regressions + " regression(s), " +
      summary.inconclusive + " inconclusive, " + summary.no_data + " without data.";
    const problems = experiment.problems || [];
    if (problems.length) {
      line += " The experiment record has validation problems — read them before acting on any verdict.";
    }
    return line;
  }

  // Where the experiment is, in one line: the arm being measured and the runs it holds.
  function progressLine(experiment) {
    if (!experiment) return "";
    const state = experiment.state;
    if (FINAL_STATES.includes(state)) return "";
    const wanted = experiment.runs_per_arm || 1;
    const done = (arm) => ((experiment.arms || {})[arm] || []).filter((run) => run.outcome === "completed").length;
    if (state === "proposed") {
      return "Baseline run 1 of " + wanted + " is being proposed.";
    }
    if (state === "collecting-baseline") {
      return "Baseline arm: " + done("baseline") + " of " + wanted + " run(s) measured.";
    }
    if (state === "awaiting-change") {
      return "The baseline is complete (" + done("baseline") + " of " + wanted + ").";
    }
    if (state === "collecting-batch") {
      return "Batch arm: " + done("batch") + " of " + wanted + " run(s) measured.";
    }
    if (state === "comparing") return "Both arms are complete; the comparison is being computed.";
    if (state === "awaiting-decision") return "Both arms are complete; the comparison is ready.";
    return "";
  }

  // What the experiment currently waits for, in plain language. Approvals are decided on the Hub
  // page — this page says so instead of reimplementing the approval machinery.
  function pendingLine(experiment) {
    if (!experiment) return "";
    const pending = experiment.pending;
    if (!pending) {
      if (experiment.awaiting_person) {
        return "Parked after a failure — only a person's retry or abandon continues it.";
      }
      if (experiment.state === "awaiting-decision") return "Waiting for a person to decide keep, revert or inconclusive.";
      if (FINAL_STATES.includes(experiment.state)) return "";
      return "";
    }
    if (pending.kind === "boot") {
      const run = (pending.arm === "baseline" ? "baseline" : "batch") + " run " + pending.run;
      if (pending.stage === "awaiting_approval") {
        return "The boot of " + run + " waits for a person's approval on the Hub page.";
      }
      if (pending.stage === "approved" || pending.stage === "executing") {
        return "The boot of " + run + " is approved and running.";
      }
      if (pending.stage === "in-flight") {
        return run + " is booted; waiting for its bench report before the deadline. " +
          "The workload spec is in the experiment record — a person starts the runner at the console.";
      }
      return "The boot of " + run + " is " + String(pending.stage || "?") + ".";
    }
    if (pending.kind === "change") {
      if (pending.stage === "awaiting_approval") {
        return "The change confirmation waits for a person on the Hub page — approving records that " +
          "the change is in effect.";
      }
      return "The change confirmation is being recorded.";
    }
    return "";
  }

  function changeLine(change) {
    if (!change) return "";
    if (change.kind === "none") return "No change — a no-op experiment measuring run-to-run variance.";
    if (change.kind === "bios-plan") {
      return "BIOS plan " + (change.plan || "?") + (change.description ? " — " + change.description : "");
    }
    if (change.kind === "thermal-plan") {
      return "Fan tuning plan " + (change.plan || "?") + (change.description ? " — " + change.description : "");
    }
    return change.description || "a manual change";
  }

  // One attempt in the history: outcome, reason, when. Partial evidence is evidence, and the
  // record never hides it.
  const ATTEMPT_LABELS = {
    declined: "Declined", expired: "Expired", boot_failed: "Boot failed", report_missing: "Report missing",
    telemetry_stale: "Telemetry stale", identity_mismatch: "Machine identity mismatch", invalid: "Not a measurement",
    aborted: "Aborted run", interrupted: "Interrupted", abandoned: "Abandoned", assembled: "Assembled",
  };

  function attemptLabel(outcome) { return ATTEMPT_LABELS[outcome] || String(outcome || "?"); }

  function attemptTone(outcome) {
    if (outcome === "assembled") return "";
    return "fault";
  }

  function attemptLine(attempt) {
    let line = (attempt.arm ? attempt.arm + " run " + (attempt.index || "?") + ": " : "") +
      attemptLabel(attempt.outcome);
    if (attempt.reason) line += " — " + attempt.reason;
    return line;
  }

  // The final state's explanation, honestly labelled: a decision is a record, not a mutation.
  function decisionLine(experiment) {
    if (!experiment || !FINAL_STATES.includes(experiment.state)) return "";
    if (experiment.state === "abandoned") return experiment.detail || "Abandoned.";
    const decision = experiment.decision || {};
    const who = decision.by ? " by " + decision.by : "";
    if (experiment.state === "kept") return "Recorded as kept" + who + ": the change stays.";
    if (experiment.state === "reverted") {
      return "Recorded as reverted" + who + ". The rollback itself belongs to the change's own " +
        "machinery; this record is the experiment's decision, not proof the rollback happened.";
    }
    return "Recorded as inconclusive" + who + ": the measurement did not separate the change from " +
      "the noise. More runs per arm is the honest next step.";
  }

  // The create form's POST body: only what the form carries, validated client-side for the
  // obvious mistakes (the server validates for real).
  function createPayload(fields) {
    const payload = {
      server: String(fields.server || "").trim(),
      workload: String(fields.workload || "").trim(),
      image: String(fields.image || "").trim(),
      runs_per_arm: parseInt(fields.runs_per_arm, 10) || 1,
    };
    const note = String(fields.note || "").trim();
    if (note) payload.note = note;
    const target = String(fields.target_id || "").trim();
    if (target) payload.target_id = target;
    const kind = fields.change_kind || "manual";
    const change = { kind };
    if (kind === "bios-plan" || kind === "thermal-plan") {
      change.plan = String(fields.change_plan || "").trim();
    }
    const description = String(fields.change_description || "").trim();
    if (description) change.description = description;
    payload.change = change;
    return payload;
  }

  // Role gating: viewing is for everyone signed in; proposing and deciding are operator actions,
  // same as the API enforces.
  function canAct(role) { return role === "operator" || role === "admin"; }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { stateLabel, stateTone, verdictTone, verdictLabel, phaseLabel, metricLabel, metricUnit,
      numberLabel, armLabel, verdictRows, summaryLine, progressLine, pendingLine, changeLine, attemptLabel,
      attemptTone, attemptLine, decisionLine, createPayload, canAct, FINAL_STATES, RESULT_LABELS };
  }

  // ---- the page wiring ----------------------------------------------------------------------

  function $(id) { return document.getElementById(id); }

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      method: "GET",
      headers: { "Content-Type": "application/json" },
    }, options || {}, options && options.body ? { body: JSON.stringify(options.body) } : {}));
    if (response.status === 401 && root.location) {
      root.location.href = "/login.html?next=" + encodeURIComponent("/experiments.html");
      throw new Error("sign in again");
    }
    let data = null;
    try { data = await response.json(); } catch (error) { /* empty answers stay null */ }
    if (!response.ok) throw new Error((data && data.error) || ("request failed (" + response.status + ")"));
    return data;
  }

  function node(tag, text, tone) {
    const el = document.createElement(tag);
    if (text !== undefined && text !== null) el.textContent = text;
    if (tone) el.dataset.tone = tone;
    return el;
  }

  function showError(error) {
    const box = $("experiments-error");
    if (!box) return;
    box.hidden = !error;
    box.textContent = error ? String(error.message || error) : "";
  }

  function renderList(state) {
    const list = $("experiments-list");
    if (!list) return;
    list.textContent = "";
    const experiments = (state.data && state.data.experiments) || [];
    if (!experiments.length) {
      list.appendChild(node("p", "No experiments yet. Propose the first one above — it measures " +
        "the server the hub's fan controller watches.", ""));
      return;
    }
    for (const experiment of experiments) {
      const card = node("div", null);
      card.className = "exp-card";
      card.dataset.tone = stateTone(experiment.state);
      const head = node("div", null);
      head.className = "exp-card-head";
      const title = node("button", experiment.id + " · " + experiment.server + " · " + experiment.workload, null);
      title.type = "button";
      title.className = "exp-card-title";
      title.addEventListener("click", () => select(state, experiment.id));
      head.appendChild(title);
      const pill = node("span", stateLabel(experiment.state));
      pill.className = "exp-pill";
      pill.dataset.tone = stateTone(experiment.state);
      head.appendChild(pill);
      card.appendChild(head);
      const line = pendingLine(experiment) || progressLine(experiment) || decisionLine(experiment) || "";
      if (line) card.appendChild(node("p", line, null)).className = "exp-line";
      list.appendChild(card);
    }
  }

  function renderDetail(state) {
    const detail = $("experiment-detail");
    if (!detail) return;
    detail.textContent = "";
    const experiment = state.selected;
    if (!experiment) {
      detail.hidden = true;
      return;
    }
    detail.hidden = false;

    const head = node("div", null);
    head.className = "exp-detail-head";
    const pill = node("span", stateLabel(experiment.state));
    pill.className = "exp-pill";
    pill.dataset.tone = stateTone(experiment.state);
    head.appendChild(pill);
    head.appendChild(node("h2", experiment.id + " — " + experiment.server + " · " + experiment.workload));
    detail.appendChild(head);

    if (experiment.detail) detail.appendChild(node("p", experiment.detail)).className = "exp-detail-note";
    const progress = progressLine(experiment);
    if (progress) detail.appendChild(node("p", progress)).className = "exp-line";
    const pending = pendingLine(experiment);
    if (pending) {
      const line = node("p", pending);
      line.className = "exp-pending";
      detail.appendChild(line);
    }

    const facts = node("dl", null);
    facts.className = "exp-facts";
    const fact = (name, value) => {
      facts.appendChild(node("dt", name));
      facts.appendChild(node("dd", value || "—"));
    };
    fact("Image", experiment.image);
    fact("Runs per arm", String(experiment.runs_per_arm || 1));
    fact("Change", changeLine(experiment.change));
    fact("Machine", (experiment.machine || {}).board || ((experiment.machine || {}).host) || "—");
    fact("Proposed by", experiment.created_by);
    detail.appendChild(facts);

    // The decision controls for a measured experiment, operator and admin only. Reverting is a
    // record — the control says what it means.
    if (experiment.state === "awaiting-decision") {
      const actions = node("div", null);
      actions.className = "exp-actions";
      if (!canAct(state.role)) {
        actions.appendChild(node("p", "The decision is an operator action; you are signed in as " +
          (state.role || "viewer") + "."));
      } else {
        for (const [decision, label, title] of [
          ["keep", "Keep the change", "Record that the change stays"],
          ["revert", "Revert", "Record the revert decision — the rollback itself is the change's own machinery"],
          ["inconclusive", "Inconclusive", "Record that the measurement did not separate the change from the noise"],
        ]) {
          const button = node("button", label);
          button.type = "button";
          button.title = title;
          button.addEventListener("click", () => decide(state, experiment.id, decision));
          actions.appendChild(button);
        }
      }
      detail.appendChild(actions);
    }

    // Retry/abandon for a live experiment that is not mid-step.
    if (!FINAL_STATES.includes(experiment.state) && canAct(state.role)) {
      const actions = node("div", null);
      actions.className = "exp-actions";
      if (experiment.awaiting_person) {
        const retry = node("button", "Retry the step");
        retry.type = "button";
        retry.addEventListener("click", () => act(state, experiment.id, "retry"));
        actions.appendChild(retry);
      }
      const abandon = node("button", "Abandon the experiment");
      abandon.type = "button";
      abandon.addEventListener("click", () => {
        if (root.confirm("Abandon " + experiment.id + "? Nothing more runs; the record stays.")) {
          act(state, experiment.id, "abandon");
        }
      });
      actions.appendChild(abandon);
      detail.appendChild(actions);
    }

    // The verdict table with its numbers.
    if (experiment.comparison && experiment.comparison.phases &&
        Object.keys(experiment.comparison.phases).length) {
      const summary = node("p", summaryLine(experiment));
      summary.className = "exp-summary";
      detail.appendChild(summary);
      for (const problem of experiment.problems || []) {
        const line = node("li", problem);
        line.dataset.severity = "high";
        detail.appendChild(line);
      }
      const table = node("table", null);
      table.className = "exp-table";
      const headRow = node("tr", null);
      for (const column of ["Phase", "Metric", "Baseline", "With the change", "Delta", "Noise floor", "Verdict"]) {
        headRow.appendChild(node("th", column));
      }
      table.appendChild(headRow);
      for (const row of verdictRows(experiment.comparison)) {
        const tr = node("tr", null);
        tr.appendChild(node("td", row.phaseLabel));
        tr.appendChild(node("td", row.metric));
        tr.appendChild(node("td", row.baseline));
        tr.appendChild(node("td", row.batch));
        tr.appendChild(node("td", row.delta));
        tr.appendChild(node("td", row.floor));
        const verdict = node("td", row.verdictLabel);
        verdict.dataset.tone = row.tone;
        tr.appendChild(verdict);
        table.appendChild(tr);
      }
      detail.appendChild(table);
      const dropped = (experiment.comparison.dropped || {});
      if (dropped.baseline || dropped.batch) {
        detail.appendChild(node("p", (dropped.baseline || 0) + " baseline and " + (dropped.batch || 0) +
          " batch run(s) were dropped from the comparison as invalid — they are in the attempt history below."))
          .className = "exp-note";
      }
    }

    // Arms and attempts: the evidence record.
    for (const arm of ["baseline", "batch"]) {
      const runs = ((experiment.arms || {})[arm]) || [];
      if (!runs.length) continue;
      const section = node("div", null);
      section.appendChild(node("h3", (arm === "baseline" ? "Baseline" : "With the change") +
        " — " + runs.length + " completed run(s)"));
      for (const run of runs) {
        const windows = Object.keys(run.phases || {}).map((kind) =>
          phaseLabel(kind)).join(", ");
        section.appendChild(node("p", "Completed run (" + windows + ")" +
          (run.clock && run.clock.corrected ?
            " — the target's clock was off by " + run.clock.offset_s + " s; monotonic windows used" : "")));
      }
      detail.appendChild(section);
    }
    const attempts = experiment.attempts || [];
    if (attempts.length) {
      const section = node("div", null);
      section.appendChild(node("h3", "Attempt history — partial evidence, never measurements"));
      const list = node("ul", null);
      for (const attempt of attempts) {
        const item = node("li", attemptLine(attempt));
        item.dataset.tone = attemptTone(attempt.outcome);
        list.appendChild(item);
      }
      section.appendChild(list);
      detail.appendChild(section);
    }
  }

  async function load(state) {
    try {
      const data = await api("experiments");
      state.data = data;
      state.role = data.role || "viewer";
      // The propose form's server is the one the fan controller watches — the only server
      // experiments can bind to today. Prefill it, never overwrite what a person typed.
      const serverField = $("exp-server");
      if (serverField && !serverField.value && data.watches && data.watches.target) {
        serverField.value = data.watches.target;
        serverField.placeholder = data.watches.target;
      }
      // Proposing is an operator action; a viewer's form is disabled rather than failing at submit.
      const proposeButton = $("exp-propose");
      if (proposeButton) {
        proposeButton.disabled = !canAct(state.role);
        proposeButton.title = canAct(state.role) ? "" :
          "Proposing an experiment is an operator action; you are signed in as " + state.role + ".";
      }
      if (state.selectedId) {
        const found = (data.experiments || []).find((experiment) => experiment.id === state.selectedId);
        state.selected = found || state.selected;
      }
      renderList(state);
      renderDetail(state);
      showError(null);
    } catch (error) {
      showError(error);
    }
  }

  async function select(state, id) {
    state.selectedId = id;
    const request = state.selectRequest = {};
    try {
      const data = await api("experiments/" + id);
      if (request !== state.selectRequest) return;   // another experiment was clicked meanwhile
      state.selected = data.experiment;
      renderDetail(state);
      renderList(state);
      showError(null);
    } catch (error) {
      if (request === state.selectRequest) showError(error);
    }
  }

  // After an action on `id`: show it again, unless the person has moved on to another experiment.
  function reshow(state, id) {
    return state.selectedId === id ? select(state, id) : load(state);
  }

  function actionError(state, id, error) {
    showError(state.selectedId === id ? error : new Error(id + ": " + (error.message || error)));
  }

  async function act(state, id, action) {
    try {
      await api("experiments/" + id + "/" + action, { method: "POST", body: {} });
      await reshow(state, id);
    } catch (error) {
      actionError(state, id, error);
    }
  }

  async function decide(state, id, decision) {
    try {
      await api("experiments/" + id + "/decide", { method: "POST", body: { decision } });
      await reshow(state, id);
    } catch (error) {
      actionError(state, id, error);
    }
  }

  async function propose(state) {
    const fields = {
      server: $("exp-server") && $("exp-server").value,
      workload: $("exp-workload") && $("exp-workload").value,
      image: $("exp-image") && $("exp-image").value,
      runs_per_arm: $("exp-runs") && $("exp-runs").value,
      target_id: $("exp-target") && $("exp-target").value,
      note: $("exp-note") && $("exp-note").value,
      change_kind: $("exp-change-kind") && $("exp-change-kind").value,
      change_plan: $("exp-change-plan") && $("exp-change-plan").value,
      change_description: $("exp-change-description") && $("exp-change-description").value,
    };
    try {
      const data = await api("experiments", { method: "POST", body: createPayload(fields) });
      await load(state);
      if (data.experiment) await select(state, data.experiment.id);
    } catch (error) {
      showError(error);
    }
  }

  if (typeof document === "undefined" || !document.addEventListener) return;
  document.addEventListener("DOMContentLoaded", async () => {
    if (!$("experiments-list")) return;
    const state = { data: null, selected: null, selectedId: null, role: "viewer" };
    const form = $("experiment-propose");
    if (form) {
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        propose(state);
      });
    }
    const kindSelect = $("exp-change-kind");
    if (kindSelect) {
      kindSelect.addEventListener("change", () => {
        const planRow = $("exp-change-plan-row");
        if (planRow) {
          planRow.hidden = !(kindSelect.value === "bios-plan" || kindSelect.value === "thermal-plan");
        }
      });
    }
    await load(state);
    if (root.setInterval) root.setInterval(() => load(state), 10000);
  });
})(typeof window !== "undefined" ? window : globalThis);
