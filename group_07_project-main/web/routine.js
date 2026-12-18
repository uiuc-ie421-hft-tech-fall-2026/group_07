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

  // With `server` (the page is focused on it), the "<server>: " every finding starts with is left out.
  function findingLine(finding, server) {
    const text = server && String(finding.text).startsWith(server + ": ") ? finding.text.slice(server.length + 2) : finding.text;
    return (finding.new ? "New: " : "") + text + (finding.unconfirmed ? " (not rechecked: the BMC did not answer)" : "");
  }

  // Each finding, cleared finding and proposal carries the server it is about.
  function forServer(items, server) {
    return server ? (items || []).filter((item) => item && item.server === server) : items || [];
  }

  // The headline for one server: its own findings out of the last (fleet-wide) check.
  function serverHeadline(status, server) {
    if (!(status && status.last_run)) return headline(status);
    const findings = forServer(status.findings, server);
    const cleared = forServer(status.cleared, server).length;
    if (!findings.length) {
      return "No findings on " + server + " at the last check" + (cleared ? "; " + cleared + " cleared since the check before." : ".");
    }
    const fresh = findings.filter((finding) => finding.new).length;
    const parts = [findings.length + (findings.length === 1 ? " finding" : " findings")];
    if (fresh) parts.push(fresh + " new");
    if (cleared) parts.push(cleared + " cleared since the check before");
    return parts.join(", ") + " on " + server + ".";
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
    module.exports = { headline, serverHeadline, forServer, metaLine, findingLine, findingTone, sessionLine, canRetry, when };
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

  // Long findings are cut to two lines until clicked, and the run button keeps one width while it
  // checks (page_controls.js, which the Servers page loads first).
  function fillList(list, lines, options) {
    if (root.kvmControls) return root.kvmControls.clampList(list, lines, options);
    list.replaceChildren(...lines.map((line, index) => {
      const item = el("li", {}, line);
      if (options && options.decorate) options.decorate(item, index);
      return item;
    }));
    list.hidden = !lines.length;
    return list;
  }

  function setLabel(button, labels, current) {
    if (root.kvmControls) root.kvmControls.setLabel(button, labels, current);
    else button.textContent = labels[current];
  }

  function showError(error) {
    $("routine-error").textContent = error ? String(error.message || error) : "";
    $("routine-error").hidden = !error;
  }

  function render(status) {
    state.data = status;
    // The server the Servers page is focused on (servers.js sets it from #server-<name>), or none.
    const focus = typeof root.kvmServerFocus === "string" && root.kvmServerFocus ? root.kvmServerFocus : null;
    const findings = forServer(status.findings, focus);
    const card = $("routine-card");
    const run = status.last_run;
    const found = focus ? findings.length : run && run.summary && run.summary.findings;
    card.dataset.state = status.running ? "running" : run ? (found ? "findings" : "ok") : "empty";
    $("routine-title").textContent = focus ? "Daily routine check · " + focus : "Daily routine check";
    $("routine-headline").textContent = focus ? serverHeadline(status, focus) : headline(status);
    $("routine-meta").textContent = metaLine(status);

    const shown = findings.slice(0, 20);
    fillList($("routine-findings"), shown.map((finding) => findingLine(finding, focus)), { key: "routine-findings",
      decorate: (item, index) => item.setAttribute("data-tone", findingTone(shown[index])) });

    const actions = $("routine-sessions");
    actions.replaceChildren();
    const operator = status.role === "operator" || status.role === "admin";
    forServer(status.sessions, focus).slice(0, 3).forEach((session) => {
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

    // The check and its report cover every server, focused or not.
    const report = $("routine-report");
    report.textContent = focus ? "Latest report (all servers)" : "Latest report";
    report.hidden = !(run && run.report);
    if (run && run.report) report.setAttribute("href", "/hub/api/routine/reports/" + encodeURIComponent(run.report));

    const button = $("routine-run");
    button.hidden = !operator;
    button.disabled = !!status.running;
    setLabel(button, { idle: focus ? "Run the check now (all servers)" : "Run the check now", busy: "Checking…" },
      status.running ? "busy" : "idle");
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
    document.addEventListener("servers:focus", () => { if (state.data) render(state.data); });
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
