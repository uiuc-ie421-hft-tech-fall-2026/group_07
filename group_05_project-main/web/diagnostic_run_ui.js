document.addEventListener("DOMContentLoaded", () => {
  const select = document.getElementById("diagnostic-run-server");
  const button = document.getElementById("diagnostic-run-start");
  const status = document.getElementById("diagnostic-run-status");
  const list = document.getElementById("diagnostic-run-sources");
  const detail = document.getElementById("diagnostic-run-detail");
  const jsonView = document.getElementById("diagnostic-run-json");
  if (!select || !button || !status || !list) return;

  function render(run) {
    list.replaceChildren();
    if (detail) detail.hidden = !run;
    if (jsonView) jsonView.textContent = run ? JSON.stringify(run, null, 2) : "";
    if (!run) { status.textContent = "No diagnostic snapshot recorded."; return; }
    status.textContent = `${run.server}: recorded evidence only. Collected by ${run.recorded_by}.`;
    for (const [name, source] of Object.entries(run.sources || {})) {
      const item = document.createElement("li");
      item.textContent = `${name}${source.scope ? " (hub console; target link unverified)" : ""}: ` +
        `${source.status}${source.detail ? ` — ${source.detail}` : ""}`;
      list.append(item);
    }
  }
  async function load() {
    try {
      const [targets, latest] = await Promise.all([
        fetch("/hub/api/servers", { credentials: "same-origin" }),
        fetch("/hub/api/diagnostic-run", { credentials: "same-origin" }),
      ]);
      if (!targets.ok || !latest.ok) throw new Error("Diagnostic snapshot is unavailable.");
      const servers = (await targets.json()).servers || [];
      select.replaceChildren();
      for (const server of servers) {
        const option = document.createElement("option");
        option.value = server.name;
        option.textContent = server.name;
        select.append(option);
      }
      button.disabled = !servers.length;
      render((await latest.json()).run);
    } catch (error) { status.textContent = error.message; }
  }
  button.addEventListener("click", async () => {
    button.disabled = true;
    status.textContent = "Collecting read-only evidence…";
    try {
      const response = await fetch("/hub/api/diagnostic-run", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ server: select.value }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
      render(body.run);
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
  load();
});
