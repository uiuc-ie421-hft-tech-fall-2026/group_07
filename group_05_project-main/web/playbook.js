// An operator starts a single read-only test; the hub retains its result across restarts.
document.addEventListener("DOMContentLoaded", () => {
  const start = document.getElementById("playbook-start");
  const takeover = document.getElementById("playbook-takeover");
  const status = document.getElementById("playbook-status");
  let current = null;
  let expectedTest = null;
  start.disabled = true;
  document.addEventListener("console:status", (event) => {
    expectedTest = event.detail?.triagePreview?.next_test?.id || null;
    start.disabled = !expectedTest || current?.state === "running";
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
    start.disabled = !expectedTest || session?.state === "running";
    takeover.hidden = !session || session.state === "taken_over";
    if (!session) { status.textContent = "No diagnostic session yet."; return; }
    const data = session.result?.data;
    const flagged = Array.isArray(data?.sensors) ? data.sensors.filter((item) =>
      item && typeof item.status === "string" && !["ok", "unavailable"].includes(item.status.toLowerCase())) : [];
    const detail = session.result?.detail || (session.result?.status === "observed"
      ? `${data?.state ? `Power: ${data.state}. ` : ""}${flagged.length ?
        `${flagged.length} sensor warning or fault: ${flagged.slice(0, 3).map((item) => `${item.name} ${item.status}`).join(", ")}. ` : ""}Read-only result recorded in this session.` : "");
    const verification = session.verification;
    const followup = verification && verification.status !== "not_run"
      ? ` Follow-up: ${verification.status}. ${verification.detail || ""}` : "";
    status.textContent = `${session.test.id}: ${session.state}. ${detail}${followup}`;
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
  takeover.addEventListener("click", async () => {
    try { render(await request("/takeover", "POST", { id: current.id })); }
    catch (error) { status.textContent = error.message; }
  });
  request("").then(render).catch((error) => { status.textContent = error.message; });
});
