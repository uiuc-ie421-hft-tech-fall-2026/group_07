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

  const ROUTINE_STALE_S = 2 * 86400 + 6 * 3600;   // matches services/kvm-monitor/monitor.py
  const OVERDUE_NOTE = " This check is overdue; the daily timer has not reported recently.";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function when(text) {
    return text ? String(text).replace("T", " ").replace(/:\d\dZ$/, " UTC") : "never";
  }

  function isStale(status, nowMs) {
    if (!status || status.enabled === false) return false;
    if (status.stale === true) return true;
    const finished = status.last_run && status.last_run.finished_epoch;
    if (typeof finished !== "number" || !Number.isFinite(finished)) return false;
    const nowS = (typeof nowMs === "number" && Number.isFinite(nowMs) ? nowMs : Date.now()) / 1000;
    return nowS - finished > ROUTINE_STALE_S;
  }

  // Distinguishes no run yet, a missing report file/ID, an empty fleet run, healthy, and findings.
  function reportState(status) {
    const run = status && status.last_run;
    if (!run) return "none";
    const explicitMissing = Object.prototype.hasOwnProperty.call(run, "report") && !run.report;
    const missingFromList = Array.isArray(status.reports) && (!run.report || !status.reports.includes(run.report));
    if (explicitMissing || missingFromList) return "missing";
    const s = run.summary;
    if (!s || !s.servers) return "empty_fleet";
    return s.findings ? "findings" : "ok";
  }

  function headline(status, nowMs) {
    const rstate = reportState(status);
    if (rstate === "none") {
      return status && status.enabled === false ? "The daily check is turned off, and has not run yet."
        : "No check has run yet. The first runs at the next scheduled time, or now from the button below.";
    }
    const run = status.last_run;
    const overdue = isStale(status, nowMs) ? OVERDUE_NOTE : "";
    if (rstate === "empty_fleet") return "No servers were checked at the last run." + overdue;
    const s = run.summary || {};
    const servers = s.servers === 1 ? "1 server" : (s.servers || 0) + " servers";
    if (rstate === "missing") {
      if (!s.findings) return "The last check report is missing, so health could not be confirmed." + overdue;
      const parts = [s.findings + (s.findings === 1 ? " finding" : " findings")];
      if (s.new) parts.push(s.new + " new");
      if (s.cleared) parts.push(s.cleared + " cleared since the check before");
      return parts.join(", ") + " on " + servers + ". The saved report is missing." + overdue;
    }
    if (!s.findings) return "All " + servers + " looked healthy at the last check." + overdue;
    const parts = [s.findings + (s.findings === 1 ? " finding" : " findings")];
    if (s.new) parts.push(s.new + " new");
    if (s.cleared) parts.push(s.cleared + " cleared since the check before");
    return parts.join(", ") + " on " + servers + "." + overdue;
  }

  function metaLine(status, nowMs) {
    const parts = [];
    const run = status && status.last_run;
    if (run) {
      parts.push("Last check " + when(run.finished) + " (" + (String(run.trigger || "").startsWith("manual:")
        ? "run by " + run.trigger.slice(7) : "scheduled") + ", " + run.duration_s + " s)");
    }
    if (reportState(status) === "missing") parts.push("report missing");
    if (isStale(status, nowMs)) parts.push("overdue: timer may be stale");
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
  function serverHeadline(status, server, nowMs) {
    const rstate = reportState(status);
    if (rstate === "none") return headline(status, nowMs);
    const overdue = isStale(status, nowMs) ? OVERDUE_NOTE : "";
    if (rstate === "empty_fleet") return "No servers were checked at the last run." + overdue;
    const findings = forServer(status.findings, server);
    const cleared = forServer(status.cleared, server).length;
    if (rstate === "missing") {
      if (!findings.length) {
        return "The last check report is missing for " + server + "; health could not be confirmed." + overdue;
      }
      const fresh = findings.filter((finding) => finding.new).length;
      const parts = [findings.length + (findings.length === 1 ? " finding" : " findings")];
      if (fresh) parts.push(fresh + " new");
      if (cleared) parts.push(cleared + " cleared since the check before");
      return parts.join(", ") + " on " + server + ". The saved report is missing." + overdue;
    }
    if (!findings.length) {
      return "No findings on " + server + " at the last check" +
        (cleared ? "; " + cleared + " cleared since the check before." : ".") + overdue;
    }
    const fresh = findings.filter((finding) => finding.new).length;
    const parts = [findings.length + (findings.length === 1 ? " finding" : " findings")];
    if (fresh) parts.push(fresh + " new");
    if (cleared) parts.push(cleared + " cleared since the check before");
    return parts.join(", ") + " on " + server + "." + overdue;
  }

  function archiveSummary(archive) {
    if (!archive || typeof archive !== "object") return { status: "none", text: "" };
    if (archive.error) return { status: "failed", text: "archive failed (" + archive.error + ")" };
    if (archive.complete === false) {
      return { status: "incomplete", text: "archive incomplete (" + (archive.events || 0) + " events)" };
    }
    if (archive.complete === true) {
      return { status: "saved", text: "archive saved (" + (archive.events || 0) + " events)" };
    }
    return { status: "unknown", text: "archive status unknown" };
  }

  // Reports archive outcome, approval decision, and clear postcondition independently.
  function sessionDetails(session) {
    const rawArchive = session && (session.pre_clear_archive || (session.evidence && session.evidence.archive));
    const archive = archiveSummary(rawArchive);
    const approval = session && session.approval;
    let decision = "none";
    let decisionText = "";
    if (approval && approval.decision === "approved") {
      decision = "approved";
      decisionText = "approved" + (approval.by ? " by " + approval.by : "");
    } else if (approval && approval.decision === "declined") {
      decision = "declined";
      decisionText = "declined" + (approval.by ? " by " + approval.by : "");
    } else if (session.state === "awaiting_approval") {
      decision = "pending";
      decisionText = "pending admin approval";
    } else if (session.state === "expired") {
      decision = "expired";
      decisionText = "expired without decision";
    } else if (session.state === "blocked") {
      decision = "blocked";
      decisionText = "blocked; not proposed";
    }
    const verify = session && session.verify;
    let postcondition = "not_cleared";
    let postText = "not cleared";
    if (session.state === "done") {
      if (verify && verify.error) {
        postcondition = "unverified";
        postText = "clear sent, verify failed (" + verify.error + ")";
      } else {
        postcondition = "cleared";
        postText = verify && typeof verify.percent_used === "number"
          ? "cleared (" + verify.percent_used + "% full)" : "cleared";
      }
    } else if (session.state === "acting") {
      postcondition = "clearing";
      postText = "clearing in progress";
    } else if (session.state === "not_needed") {
      postcondition = "not_needed";
      postText = "not cleared (no longer needed)";
    } else if (session.state === "interrupted") {
      postcondition = "unknown";
      postText = "unknown (check the event log)";
    } else if (session.state === "action_failed") {
      postcondition = "failed";
      postText = "clear failed; not verified cleared";
    } else if (session.state === "not_cleared") {
      postcondition = "not_cleared";
      postText = "clear sent, log not cleared";
    }
    return { archive: archive.status, archiveText: archive.text, decision, decisionText, postcondition, postText,
      hasStructured: Boolean(rawArchive || approval || verify) };
  }

  function archiveOnlyCandidates(status, focus) {
    const sessions = (status && status.sessions) || [];
    return forServer(status && status.candidates, focus).filter((candidate) => {
      if (!candidate || !candidate.archive) return false;
      return !sessions.some((session) => session && (
        (candidate.id && session.candidate === candidate.id) ||
        (!candidate.id && session.server === candidate.server)
      ));
    });
  }

  function sessionLine(session) {
    const label = SESSION_STATES[session.state] || session.state;
    const server = session.server || "";
    let title = (session.proposal && session.proposal.title) || "Clear the event log of " + server;
    if (server && !title.includes(server)) title = server + ": " + title;
    let line = title + ": " + label + (session.detail ? ". " + session.detail : "");
    const details = sessionDetails(session);
    if (details.hasStructured) {
      const notes = [];
      if (details.archiveText) notes.push(details.archiveText);
      if (details.decisionText) notes.push("decision: " + details.decisionText);
      notes.push(details.postText);
      line += " [" + notes.join("; ") + "]";
    }
    return line;
  }

  function canRetry(session, status) {
    if (!["declined", "expired", "blocked"].includes(session.state)) return false;
    return (status.candidates || []).some((candidate) => candidate.server === session.server);
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { ROUTINE_STALE_S, headline, serverHeadline, forServer, metaLine, findingLine, findingTone,
      sessionLine, sessionDetails, archiveOnlyCandidates, canRetry, isStale, reportState, when };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  const state = { timer: null, data: null, loadGen: 0 };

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

  function hideActionControls() {
    $("routine-run").hidden = true;
    $("routine-enabled-field").hidden = true;
    $("routine-clear-grant-field").hidden = true;
    ($("routine-sessions").children || []).forEach((item) => {
      item.children = (item.children || []).filter((child) => !child || child.className === undefined ||
        !String(child.className).includes("routine-link"));
    });
  }

  function render(status) {
    state.data = status;
    // The server the Servers page is focused on (servers.js sets it from #server-<name>), or none.
    const focus = typeof root.kvmServerFocus === "string" && root.kvmServerFocus ? root.kvmServerFocus : null;
    const findings = forServer(status.findings, focus);
    const card = $("routine-card");
    const run = status.last_run;
    const rstate = reportState(status);
    const stale = isStale(status);
    const reportId = (run && run.report) || "";
    const found = focus ? findings.length : run && run.summary && run.summary.findings;
    card.dataset.state = status.running ? "running" : rstate === "none" ? "empty"
      : stale || rstate === "missing" || rstate === "empty_fleet" ? "warn" : found ? "findings" : "ok";
    $("routine-title").textContent = focus ? "Daily routine check · " + focus : "Daily routine check";
    $("routine-headline").textContent = focus ? serverHeadline(status, focus) : headline(status);
    $("routine-meta").textContent = metaLine(status);

    const shown = findings.slice(0, 20);
    fillList($("routine-findings"), shown.map((finding) => findingLine(finding, focus)), { key: "routine-findings",
      decorate: (item, index) => {
        const finding = shown[index];
        item.setAttribute("data-tone", findingTone(finding));
        item.setAttribute("data-server", finding.server || "");
        item.setAttribute("data-report", reportId);
        item.setAttribute("data-row-key", (finding.server || "") + ":" + reportId + ":" + (finding.id || index));
        if (finding.unconfirmed) item.setAttribute("data-unconfirmed", "true");
      } });

    const actions = $("routine-sessions");
    actions.replaceChildren();
    const operator = status.role === "operator" || status.role === "admin";
    const rows = [];
    forServer(status.sessions, focus).slice(0, 3).forEach((session) => {
      const details = sessionDetails(session);
      const item = el("li", {
        "data-state": session.state,
        "data-server": session.server || "",
        "data-report": reportId,
        "data-candidate": session.candidate || "",
        "data-row-key": (session.server || "") + ":" + (session.id || session.candidate || reportId),
        "data-archive": details.archive,
        "data-decision": details.decision,
        "data-postcondition": details.postcondition,
      }, sessionLine(session));
      if (operator && session.state === "awaiting_approval" && session.conversation) {
        item.appendChild(el("a", { class: "routine-link", href: "/hub.html?conversation=" + encodeURIComponent(session.conversation) },
          "Decide on the Hub page"));
      } else if (operator && canRetry(session, status)) {
        const again = el("button", { class: "btn routine-link", type: "button" }, "Propose again");
        again.addEventListener("click", () => retry(session.server));
        item.appendChild(again);
      }
      rows.push(item);
    });
    if (rows.length < 3) {
      archiveOnlyCandidates(status, focus).slice(0, 3 - rows.length).forEach((candidate) => {
        const arch = archiveSummary(candidate.archive);
        const item = el("li", {
          "data-state": "archived",
          "data-server": candidate.server || "",
          "data-report": reportId,
          "data-candidate": candidate.id || "",
          "data-row-key": (candidate.server || "") + ":" + (candidate.id || reportId),
          "data-archive": arch.status,
          "data-decision": "none",
          "data-postcondition": "not_cleared",
        }, candidate.server + ": event log " + arch.text + " (no clear proposed; not cleared)");
        rows.push(item);
      });
    }
    rows.forEach((item) => actions.appendChild(item));
    actions.hidden = !actions.children.length;

    // The check and its report cover every server, focused or not.
    const report = $("routine-report");
    const reportOk = rstate !== "none" && rstate !== "missing" && Boolean(run && run.report);
    report.textContent = focus ? "Latest report (all servers)" : "Latest report";
    report.hidden = !reportOk;
    if (reportOk) report.setAttribute("href", "/hub/api/routine/reports/" + encodeURIComponent(run.report));
    else report.removeAttribute("href");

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

  async function load(options) {
    clearTimeout(state.timer);
    const gen = ++state.loadGen;
    const preserveError = Boolean(options && options.preserveError);
    // Performance mode (poll.js) stretches the idle interval; a running sweep is still followed closely.
    const slow = (ms) => (typeof window !== "undefined" && window.kvmPoll ? window.kvmPoll.delay(ms) : ms);
    let delay = document.hidden ? 120000 : slow(30000);
    try {
      const status = await api("routine");
      // Drop any superseded response so an older pending payload can never overwrite a newer declined one.
      if (gen !== state.loadGen) return;
      if (!preserveError) showError(null);
      render(status);
      if (status.running) delay = 2500;
    } catch (error) {
      if (gen !== state.loadGen) return;
      if (error.status === 401 || error.status === 403) hideActionControls();
      // No kvm-hub yet (404) or it is restarting (502): say so and keep asking, more slowly.
      const suffix = error.status && !String(error.message || "").includes(String(error.status))
        ? " (HTTP " + error.status + ")" : "";
      if (error.status !== 401) showError(new Error("The routine check status is unavailable: " + error.message + suffix));
      delay = 60000;
    }
    state.timer = setTimeout(load, delay);
  }

  async function runNow() {
    let failed = false;
    try {
      await api("routine/run", { method: "POST", body: "{}" });
    } catch (error) {
      failed = true;
      showError(error);
    }
    load(failed ? { preserveError: true } : undefined);
  }

  async function retry(server) {
    let failed = false;
    try {
      await api("routine/retry", { method: "POST", body: JSON.stringify({ server }) });
    } catch (error) {
      failed = true;
      showError(error);
    }
    load(failed ? { preserveError: true } : undefined);
  }

  async function setEnabled(event) {
    let failed = false;
    try {
      await api("routine/settings", { method: "PUT", body: JSON.stringify({ ENABLED: event.target.checked ? "1" : "0" }) });
    } catch (error) {
      failed = true;
      showError(error);
    }
    load(failed ? { preserveError: true } : undefined);
  }

  async function setClearGrant(event) {
    let failed = false;
    try {
      await api("routine/settings", { method: "PUT", body: JSON.stringify({
        ROUTINE_CLEAR_GRANT: event.target.checked ? "1" : "0" }) });
    } catch (error) {
      failed = true;
      showError(error);
    }
    load(failed ? { preserveError: true } : undefined);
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
