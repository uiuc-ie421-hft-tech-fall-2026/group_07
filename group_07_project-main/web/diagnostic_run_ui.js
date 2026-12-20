document.addEventListener("DOMContentLoaded", () => {
  const select = document.getElementById("diagnostic-run-server");
  const button = document.getElementById("diagnostic-run-start");
  const status = document.getElementById("diagnostic-run-status");
  const list = document.getElementById("diagnostic-run-sources");
  const detail = document.getElementById("diagnostic-run-detail");
  const jsonView = document.getElementById("diagnostic-run-json");
  if (!select || !button || !status || !list) return;

  let names = [];
  let latestRun = null;
  let generation = 0;
  let busy = false;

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
  function selectionChanged() {
    generation += 1;
    button.disabled = busy || !names.includes(select.value);
    render(latestRun && latestRun.server === select.value ? latestRun : null);
  }

  function followConsole() {
    const hash = globalThis.location?.hash || "";
    let name = "";
    if (hash.startsWith("#console=")) {
      try { name = decodeURIComponent(hash.slice("#console=".length)); }
      catch { name = ""; }
    } else {
      name = names.includes(latestRun?.server) ? latestRun.server : names[0];
    }
    // A missing named target must never default to the first machine.
    select.value = names.includes(name) ? name : "";
    selectionChanged();
    if (!select.value) status.textContent = "Select an available server to collect evidence.";
  }

  select.addEventListener("change", selectionChanged);
  globalThis.addEventListener?.("hashchange", followConsole);

  async function load() {
    try {
      const [targets, latest] = await Promise.all([
        fetch("/hub/api/servers", { credentials: "same-origin" }),
        fetch("/hub/api/diagnostic-run", { credentials: "same-origin" }),
      ]);
      if (!targets.ok || !latest.ok) throw new Error("Diagnostic snapshot is unavailable.");
      const servers = (await targets.json()).servers || [];
      latestRun = (await latest.json()).run;
      names = servers.map((server) => server.name);
      select.replaceChildren();
      for (const server of servers) {
        const option = document.createElement("option");
        option.value = server.name;
        option.textContent = server.name;
        select.append(option);
      }
      followConsole();
    } catch (error) { status.textContent = error.message; }
  }
  button.addEventListener("click", async () => {
    const server = select.value;
    if (busy || !names.includes(server)) return;
    const started = generation;
    busy = true;
    button.disabled = true;
    status.textContent = "Collecting read-only evidence…";
    try {
      const response = await fetch("/hub/api/diagnostic-run", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ server }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
      if (started !== generation) return;
      if (body.run?.server !== server) throw new Error("Diagnostic response did not match the selected server.");
      latestRun = body.run;
      render(latestRun);
    } catch (error) {
      if (started === generation) status.textContent = error.message;
    } finally {
      busy = false;
      button.disabled = !names.includes(select.value);
    }
  });
  load();
});
