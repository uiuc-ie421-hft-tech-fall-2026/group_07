// The hub agent's daily routine check on the Servers page: the last read-only sweep, what it found
// (new findings marked), the event-log clears it proposed and what came of them, and, for admins, the
// switch that turns it off. Reads kvm-hub's /hub/api/routine (services/kvm-hub/routine.py).
(function (root) {
  "use strict";

  const SESSION_STATES = {
    awaiting_approval: "waiting for an admin's approval",
    acting: "clearing now",
    done: "cleared",
    declined: "declined; nothing was done",
    expired: "expired; nothing was done",
    blocked: "not proposed",
    not_needed: "not needed any more",
    not_cleared: "sent, but the log did not clear",
    not_run: "approved, but not run",
    action_failed: "the clear failed",
    interrupted: "interrupted by a hub restart",
  };

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function when(text) {
    return text ? String(text).replace("T", " ").replace(/:\d\dZ$/, " UTC") : "never";
  }

  function headline(status) {
    const run = status && status.last_run;
    if (!run) {
      return status && status.enabled === false ? "The daily check is turned off, and has not run yet."
        : "No check has run yet. The first runs at the next scheduled time, or now from the button below.";
    }
    const s = run.summary || {};
    const servers = s.servers === 1 ? "1 server" : (s.servers || 0) + " servers";
    if (!s.findings) return "All " + servers + " looked healthy at the last check.";
    const parts = [s.findings + (s.findings === 1 ? " finding" : " findings")];
    if (s.new) parts.push(s.new + " new");
    if (s.cleared) parts.push(s.cleared + " cleared since the check before");
    return parts.join(", ") + " on " + servers + ".";
  }

  function metaLine(status) {
    const parts = [];
    const run = status && status.last_run;
    if (run) {
      parts.push("Last check " + when(run.finished) + " (" + (String(run.trigger || "").startsWith("manual:")
        ? "run by " + run.trigger.slice(7) : "scheduled") + ", " + run.duration_s + " s)");
    }
    if (status && status.enabled === false) parts.push("turned off: scheduled checks are skipped");
    else if (status && status.schedule) parts.push("runs " + status.schedule);
    if (status && status.running) parts.push("running now…");
    return parts.join(" · ");
  }

  function findingTone(finding) {
    return finding.severity === "fault" ? "fault" : finding.severity === "warn" ? "warn" : "ok";
  }

  function findingLine(finding) {
    return (finding.new ? "New: " : "") + finding.text + (finding.unconfirmed ? " (not rechecked: the BMC did not answer)" : "");
  }

  function sessionLine(session) {
    const label = SESSION_STATES[session.state] || session.state;
    const title = (session.proposal && session.proposal.title) || "Clear the event log of " + session.server;
    return title + ": " + label + (session.detail ? ". " + session.detail : "");
  }

  function canRetry(session, status) {
    if (!["declined", "expired", "blocked"].includes(session.state)) return false;
    return (status.candidates || []).some((candidate) => candidate.server === session.server);
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { headline, metaLine, findingLine, findingTone, sessionLine, canRetry, when };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  const state = { timer: null, data: null };

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === undefined || value === null) return;
      if (key === "class") node.className = value; else node.setAttribute(key, value);
    });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showError(error) {
    $("routine-error").textContent = error ? String(error.message || error) : "";
    $("routine-error").hidden = !error;
  }

  function render(status) {
    state.data = status;
    const card = $("routine-card");
    const run = status.last_run;
    card.dataset.state = status.running ? "running" : run ? (run.summary && run.summary.findings ? "findings" : "ok") : "empty";
    $("routine-headline").textContent = headline(status);
    $("routine-meta").textContent = metaLine(status);

    const list = $("routine-findings");
    list.replaceChildren();
    (status.findings || []).slice(0, 20).forEach((finding) => {
      list.appendChild(el("li", { "data-tone": findingTone(finding) }, findingLine(finding)));
    });
    list.hidden = !(status.findings || []).length;

    const actions = $("routine-sessions");
    actions.replaceChildren();
    const operator = status.role === "operator" || status.role === "admin";
    (status.sessions || []).slice(0, 3).forEach((session) => {
      const item = el("li", { "data-state": session.state }, sessionLine(session));
      if (session.state === "awaiting_approval" && session.conversation) {
        item.appendChild(el("a", { class: "routine-link", href: "/hub.html?conversation=" + encodeURIComponent(session.conversation) },
          "Decide on the Hub page"));
      } else if (operator && canRetry(session, status)) {
        const again = el("button", { class: "btn routine-link", type: "button" }, "Propose again");
        again.addEventListener("click", () => retry(session.server));
        item.appendChild(again);
      }
      actions.appendChild(item);
    });
    actions.hidden = !actions.children.length;

    const report = $("routine-report");
    report.hidden = !(run && run.report);
    if (run && run.report) report.setAttribute("href", "/hub/api/routine/reports/" + encodeURIComponent(run.report));

    const button = $("routine-run");
    button.hidden = !operator;
    button.disabled = !!status.running;
    button.textContent = status.running ? "Checking…" : "Run the check now";
    const manual = status.last_manual;
    if (manual && manual.status && !["ok", "findings"].includes(manual.status)) {
      showError(new Error("The check run by " + manual.by + " did not finish: " + (manual.detail || manual.status)));
    }

    $("routine-enabled-field").hidden = status.role !== "admin";
    $("routine-enabled").checked = !!status.enabled;
    $("routine-clear-grant-field").hidden = status.role !== "admin";
    $("routine-clear-grant").checked = status.settings && status.settings.ROUTINE_CLEAR_GRANT === "1";
  }

  async function load() {
    clearTimeout(state.timer);
    // Performance mode (poll.js) stretches the idle interval; a running sweep is still followed closely.
    const slow = (ms) => (typeof window !== "undefined" && window.kvmPoll ? window.kvmPoll.delay(ms) : ms);
    let delay = document.hidden ? 120000 : slow(30000);
    try {
      const status = await api("routine");
      render(status);
      showError(null);
      if (status.running) delay = 2500;
    } catch (error) {
      // No kvm-hub yet (404) or it is restarting (502): say so and keep asking, more slowly.
      if (error.status !== 401) showError(new Error("The routine check status is unavailable: " + error.message));
      delay = 60000;
    }
    state.timer = setTimeout(load, delay);
  }

  async function runNow() {
    try {
      await api("routine/run", { method: "POST", body: "{}" });
    } catch (error) {
      showError(error);
    }
    load();
  }

  async function retry(server) {
    try {
      await api("routine/retry", { method: "POST", body: JSON.stringify({ server }) });
    } catch (error) {
      showError(error);
    }
    load();
  }

  async function setEnabled(event) {
    try {
      await api("routine/settings", { method: "PUT", body: JSON.stringify({ ENABLED: event.target.checked ? "1" : "0" }) });
    } catch (error) {
      showError(error);
    }
    load();
  }

  async function setClearGrant(event) {
    try {
      await api("routine/settings", { method: "PUT", body: JSON.stringify({
        ROUTINE_CLEAR_GRANT: event.target.checked ? "1" : "0" }) });
    } catch (error) {
      showError(error);
    }
    load();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("routine-card")) return;
    $("routine-run").addEventListener("click", runNow);
    $("routine-enabled").addEventListener("change", setEnabled);
    $("routine-clear-grant").addEventListener("change", setClearGrant);
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
