// An operator starts a single read-only test; the hub retains its result across restarts.
// Every actionable preview and session stays bound to the server whose console is displayed.
document.addEventListener("DOMContentLoaded", () => {
  const start = document.getElementById("playbook-start");
  const followup = document.getElementById("playbook-continue");
  const verify = document.getElementById("playbook-verify");
  const inspectImage = document.getElementById("playbook-inspect-image");
  const takeover = document.getElementById("playbook-takeover");
  const status = document.getElementById("playbook-status");
  const action = document.getElementById("playbook-action");
  const actionNote = document.getElementById("playbook-action-note");
  const cmosButton = document.getElementById("playbook-cmos-proposal");
  const cmosNote = document.getElementById("playbook-cmos");
  const cmosReviewLine = document.getElementById("playbook-cmos-review-line");
  const cmosReview = document.getElementById("playbook-cmos-review");
  const SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;
  let current = null;
  let expectedTest = null;
  let expectedTestDetails = null;
  let previewTarget = null;
  let previewRevision = null;
  let previewScope = [];
  let previewSeenAt = null;
  let selectionNotice = "";
  let actionSerial = 0;
  let cmosSerial = 0;  // the CMOS proposal is a read of its own: neither cancels the other

  function consoleTarget() {
    if (typeof location === "undefined") return null;
    const match = /^#console=(.*)$/.exec(location.hash || "");
    if (!match) return null;
    let name = null;
    try { name = decodeURIComponent(match[1]); } catch { name = null; }
    return name && SERVER_NAME.test(name) ? name : null;
  }
  let selected = consoleTarget();

  function sessionServer(session) {
    return session?.target?.server || session?.result?.server || null;
  }
  function sessionRevision(session) {
    return session?.target?.endpoint_revision || session?.result?.endpoint_revision || null;
  }
  function targetArguments(server, revision) {
    const body = {};
    if (server) body.server = server;
    if (revision) body.endpoint_revision = revision;
    return body;
  }
  function scopeText(scope) {
    return Array.isArray(scope) && scope.length ? scope.join(", ") : "selected BMC evidence";
  }
  function timeText(value) {
    if (!value) return "unknown time";
    try { return new Date(value).toLocaleTimeString(); } catch { return "unknown time"; }
  }
  function previewLine() {
    if (!expectedTest) return "";
    const manual = expectedTestDetails?.method === "manual" ? " Manual-only step: the hub cannot run it automatically." : "";
    return `Preview for ${previewTarget || "the default target"}: ${expectedTest}; evidence ${scopeText(previewScope)}; seen ${timeText(previewSeenAt)}.${manual}`;
  }

  async function request(path, method = "GET", body) {
    const response = await fetch("/hub/api/agent/playbook" + path, {
      method, credentials: "same-origin", headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
    return result.session;
  }

  function render(session) {
    current = session;
    const server = sessionServer(session);
    const mismatched = Boolean(session && selected && (!server || server !== selected));
    const busy = ["running", "verifying", "inspecting_image"].includes(session?.state);
    const currentBlocksStart = !mismatched && ["running", "awaiting_next_test"].includes(session?.state);
    start.disabled = !expectedTest || currentBlocksStart ||
      Boolean(selected && previewTarget && previewTarget !== selected);
    followup.hidden = mismatched || session?.state !== "awaiting_next_test" || !session.next_test?.id;
    followup.disabled = busy;
    if (!followup.hidden) followup.textContent = `Run ${session.next_test.id}`;
    const firstResult = session?.steps?.[0]?.result || session?.result;
    verify.hidden = mismatched || !["observed", "taken_over", "needs_operator"].includes(session?.state) ||
      firstResult?.status !== "observed";
    verify.disabled = busy;
    inspectImage.hidden = mismatched || !session?.id || ["running", "verifying", "inspecting_image"].includes(session.state);
    inspectImage.disabled = busy;
    takeover.hidden = mismatched || !session || session.state === "taken_over";
    takeover.disabled = busy;
    if (action) action.hidden = mismatched || session?.state !== "taken_over";
    if (!session) {
      status.textContent = selectionNotice || previewLine() || "No diagnostic session yet.";
      return;
    }
    if (mismatched) {
      const bound = server
        ? `Diagnostic session is bound to ${server}; select ${server} before acting on it.`
        : "Diagnostic session has no target binding; it stays read-only here.";
      status.textContent = previewLine() ? `${previewLine()} ${bound}` : bound;
      return;
    }
    const data = session.result?.data;
    const flagged = Array.isArray(data?.sensors) ? data.sensors.filter((item) =>
      item && typeof item.status === "string" && !["ok", "unavailable"].includes(item.status.toLowerCase())) : [];
    const detail = session.result?.detail || (session.result?.status === "observed"
      ? `${data?.state ? `Power: ${data.state}. ` : ""}${flagged.length ?
        `${flagged.length} sensor warning or fault: ${flagged.slice(0, 3).map((item) => `${item.name} ${item.status}`).join(", ")}. ` : ""}Read-only result recorded in this session.` : "");
    const verification = session.verification;
    const followupText = verification && verification.status !== "not_run"
      ? ` Follow-up: ${verification.status}. ${verification.detail || ""}` : "";
    const outcome = session.outcome ? ` Outcome check: ${session.outcome.status}. ${session.outcome.detail}` : "";
    const image = session.image_inspection ? ` Image inspection: ${session.image_inspection.status}. ` +
      (session.image_inspection.text || session.image_inspection.detail || "") : "";
    const manualStep = session.test?.method === "manual" ? " Manual-only step: the hub cannot run it automatically." : "";
    const manual = session.manual_actions?.length ?
      ` Operator-reported work (${session.manual_actions.length}): ${session.manual_actions.at(-1).note}. Recheck the first observation to assess the result.` : "";
    const target = server ? `Target ${server} · ` : "";
    status.textContent = `${target}${session.test.id}: ${session.state}. ${detail}${followupText}${outcome}${image}${manualStep}${manual}`;
  }

  function notePreview(event) {
    const preview = event.detail?.triagePreview;
    const server = preview?.target?.server || null;
    const id = preview?.next_test?.id || null;
    if (!id || (selected && server !== selected)) {
      expectedTest = null;
      expectedTestDetails = null;
      previewTarget = null;
      previewRevision = null;
      render(current);
      return;
    }
    expectedTest = id;
    expectedTestDetails = preview.next_test;
    previewTarget = server;
    previewRevision = preview?.target?.endpoint_revision || null;
    previewScope = preview?.evidence_scope;
    previewSeenAt = preview?.observed_at || preview?.generated_at || preview?.observed_at_unix_ms ||
      event.detail?.observation?.observed_at_unix_ms || event.detail?.updatedAt;
    selectionNotice = "";
    render(current);
  }
  document.addEventListener("console:status", notePreview);

  function selectionChanged() {
    const next = consoleTarget();
    if (next === selected) return;
    selected = next;
    actionSerial += 1;
    expectedTest = null;
    expectedTestDetails = null;
    previewTarget = null;
    previewRevision = null;
    selectionNotice = next ? `Server changed to ${next}; wait for its fresh preview.` :
      "Server selection changed; wait for a fresh preview.";
    cmosSerial += 1;
    if (cmosButton) cmosButton.disabled = false;
    clearCmosProposal();
    render(current);
  }
  if (typeof window !== "undefined") window.addEventListener("hashchange", selectionChanged);

  async function run(path, body, pendingText, button) {
    const serial = ++actionSerial;
    const targetAtStart = selected;
    if (button) button.disabled = true;
    if (pendingText) status.textContent = pendingText;
    try {
      const session = await request(path, "POST", body);
      if (serial !== actionSerial || selected !== targetAtStart) return null;
      const server = sessionServer(session);
      if (selected && (!server || server !== selected)) return null;
      render(session);
      return session;
    } catch (error) {
      if (serial === actionSerial && selected === targetAtStart) {
        status.textContent = error.message;
        if (button) button.disabled = false;
        if (path === "") document.dispatchEvent(new CustomEvent("console:refresh"));
      }
      return null;
    }
  }

  start.addEventListener("click", async () => {
    if (!expectedTest) return;
    await run("", { expected_test: expectedTest, ...targetArguments(previewTarget || selected, previewRevision) },
        "Running the read-only test…", start);
  });
  followup.addEventListener("click", async () => {
    if (!current?.next_test?.id) return;
    await run("/continue", {
      id: current.id, expected_test: current.next_test.id,
      ...targetArguments(sessionServer(current), sessionRevision(current)),
    }, `Running ${current.next_test.id}…`, followup);
  });
  verify.addEventListener("click", async () => {
    if (!current?.id) return;
    await run("/verify", { id: current.id, ...targetArguments(sessionServer(current), sessionRevision(current)) },
        "Rechecking the first observation…", verify);
  });
  inspectImage.addEventListener("click", async () => {
    if (!current?.id) return;
    await run("/inspect-image", { id: current.id, ...targetArguments(sessionServer(current), sessionRevision(current)) },
        "Checking for a fresh frame…", inspectImage);
  });
  takeover.addEventListener("click", async () => {
    if (!current?.id) return;
    await run("/takeover", { id: current.id }, "Taking over; pending automatic progression is cancelled.", takeover);
  });
  action?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!current?.id) return;
    const button = action.querySelector("button");
    const session = await run("/action", { id: current.id, note: actionNote.value }, "", button);
    if (button) button.disabled = false;
    if (session) actionNote.value = "";
  });
  function clearCmosProposal() {
    if (cmosNote) { cmosNote.hidden = true; cmosNote.textContent = ""; }
    if (cmosReviewLine) cmosReviewLine.hidden = true;
  }

  cmosButton?.addEventListener("click", async () => {
    if (!selected) {
      if (cmosNote) {
        cmosNote.hidden = false;
        cmosNote.textContent = "Select a server in the console before preparing a CMOS-clear proposal.";
      }
      if (cmosReviewLine) cmosReviewLine.hidden = true;
      return;
    }
    const serial = ++cmosSerial;
    const targetAtStart = selected;
    cmosButton.disabled = true;
    try {
      // Read-only GET: the answer is evidence and wording only. Nothing is posted, no token
      // exists anywhere in this flow, and the review link only opens the existing admin page.
      const response = await fetch(`/hub/api/agent/playbook/cmos-proposal?server=${encodeURIComponent(selected)}`,
        { credentials: "same-origin" });
      const answer = await response.json();
      if (!response.ok) throw new Error(answer.error || `HTTP ${response.status}`);
      if (serial !== cmosSerial || selected !== targetAtStart) return;
      if (answer?.status === "proposal" && answer.proposal?.server === selected) {
        const proposal = answer.proposal;
        cmosNote.hidden = false;
        cmosNote.textContent =
          `CMOS-clear proposal for ${proposal.server}: the console's pins reach ${proposal.controller_machine}, ` +
          `power ${proposal.power_state} sampled ${timeText(proposal.sampled_at)} (mapping revision ` +
          `${proposal.mapping_revision}, layout v${proposal.layout_version}). ${proposal.reason} ` +
          `${proposal.manual_recovery}`;
        cmosReview.href = `#console=${encodeURIComponent(selected)}`;
        cmosReview.textContent = `Open the console review for ${selected}`;
        cmosReviewLine.hidden = false;
        if (!cmosReview.dataset.bound) {
          cmosReview.dataset.bound = "1";
          cmosReview.addEventListener("click", () => {
            // The CMOS decision lives in the Control tab; a bare hash change leaves it hidden.
            const tab = document.querySelector?.('[data-tab-button="control"]');
            if (tab && typeof tab.click === "function") tab.click();
          });
        }
      } else {
        cmosNote.hidden = false;
        cmosNote.textContent = answer?.detail || "The CMOS-clear proposal was refused.";
        cmosReviewLine.hidden = true;
      }
    } catch (error) {
      if (serial === cmosSerial && selected === targetAtStart) {
        cmosNote.hidden = false;
        cmosNote.textContent = error.message;
        cmosReviewLine.hidden = true;
      }
    } finally {
      if (serial === cmosSerial) cmosButton.disabled = false;
    }
  });

  const initialSerial = actionSerial;
  request("").then((session) => {
    if (actionSerial === initialSerial) render(session);
  }).catch((error) => {
    if (actionSerial === initialSerial) status.textContent = error.message;
  });
});
