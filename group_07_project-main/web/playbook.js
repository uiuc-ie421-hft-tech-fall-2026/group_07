// An operator starts a single read-only test; the hub retains its result across restarts.
document.addEventListener("DOMContentLoaded", () => {
  const start = document.getElementById("playbook-start");
  const followup = document.getElementById("playbook-continue");
  const verify = document.getElementById("playbook-verify");
  const inspectImage = document.getElementById("playbook-inspect-image");
  const takeover = document.getElementById("playbook-takeover");
  const status = document.getElementById("playbook-status");
  const action = document.getElementById("playbook-action");
  const actionNote = document.getElementById("playbook-action-note");
  let current = null;
  let expectedTest = null;
  start.disabled = true;
  document.addEventListener("console:status", (event) => {
    expectedTest = event.detail?.triagePreview?.next_test?.id || null;
    start.disabled = !expectedTest || ["running", "awaiting_next_test"].includes(current?.state);
  });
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
    start.disabled = !expectedTest || ["running", "awaiting_next_test"].includes(session?.state);
    followup.hidden = session?.state !== "awaiting_next_test" || !session.next_test?.id;
    followup.disabled = false;
    if (!followup.hidden) followup.textContent = `Run ${session.next_test.id}`;
    const firstResult = session?.steps?.[0]?.result || session?.result;
    verify.hidden = !["observed", "taken_over", "needs_operator"].includes(session?.state) ||
      firstResult?.status !== "observed";
    verify.disabled = false;
    inspectImage.hidden = !session?.id || ["running", "verifying", "inspecting_image"].includes(session.state);
    inspectImage.disabled = false;
    takeover.hidden = !session || session.state === "taken_over";
    if (action) action.hidden = session?.state !== "taken_over";
    if (!session) { status.textContent = "No diagnostic session yet."; return; }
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
    const manual = session.manual_actions?.length ?
      ` Operator-reported work (${session.manual_actions.length}): ${session.manual_actions.at(-1).note}. Recheck the first observation to assess the result.` : "";
    status.textContent = `${session.test.id}: ${session.state}. ${detail}${followupText}${outcome}${image}${manual}`;
  }
  start.addEventListener("click", async () => {
    start.disabled = true;
    status.textContent = "Running the read-only test…";
    try { render(await request("", "POST", { expected_test: expectedTest })); }
    catch (error) {
      status.textContent = error.message;
      start.disabled = false;
      document.dispatchEvent(new CustomEvent("console:refresh"));
    }
  });
  followup.addEventListener("click", async () => {
    if (!current?.next_test?.id) return;
    followup.disabled = true;
    status.textContent = `Running ${current.next_test.id}…`;
    try { render(await request("/continue", "POST", {
      id: current.id, expected_test: current.next_test.id,
    })); }
    catch (error) { status.textContent = error.message; followup.disabled = false; }
  });
  verify.addEventListener("click", async () => {
    if (!current?.id) return;
    verify.disabled = true;
    status.textContent = "Rechecking the first observation…";
    try { render(await request("/verify", "POST", { id: current.id })); }
    catch (error) { status.textContent = error.message; verify.disabled = false; }
  });
  inspectImage.addEventListener("click", async () => {
    if (!current?.id) return;
    inspectImage.disabled = true;
    status.textContent = "Checking for a fresh frame…";
    try { render(await request("/inspect-image", "POST", { id: current.id })); }
    catch (error) { status.textContent = error.message; inspectImage.disabled = false; }
  });
  takeover.addEventListener("click", async () => {
    try { render(await request("/takeover", "POST", { id: current.id })); }
    catch (error) { status.textContent = error.message; }
  });
  action?.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!current?.id) return;
    const button = action.querySelector("button");
    button.disabled = true;
    try {
      render(await request("/action", "POST", { id: current.id, note: actionNote.value }));
      actionNote.value = "";
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
  request("").then(render).catch((error) => { status.textContent = error.message; });
});
