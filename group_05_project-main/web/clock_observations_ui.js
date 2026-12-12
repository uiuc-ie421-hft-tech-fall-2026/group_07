// Present imported PTP device discovery without inferring synchronization.
document.addEventListener("DOMContentLoaded", () => {
  const refresh = document.getElementById("clock-observation-refresh");
  const status = document.getElementById("clock-observation-status");
  const list = document.getElementById("clock-observation-list");
  if (!refresh || !status || !list) return;
  refresh.addEventListener("click", async () => {
    refresh.disabled = true;
    list.replaceChildren();
    status.textContent = "Loading the latest rescue clock observation…";
    try {
      const response = await fetch("/api/diagnostics/clock/latest", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const record = await response.json();
      if (!record) {
        status.textContent = "No imported rescue clock observation. No timing health conclusion is available.";
        return;
      }
      const clocks = Array.isArray(record.clocks) ? record.clocks.slice(0, 16) : [];
      status.textContent = `${record.machine_id || "Unknown target"} · ${record.observed_at || "time unknown"}: ` +
        `${clocks.length} PTP device(s) discovered. Synchronization, offset, and drift are unmeasured.`;
      for (const clock of clocks) {
        const item = document.createElement("li");
        item.textContent = `${clock.id || "PTP device"}${clock.name ? ` · ${clock.name}` : ""}`;
        list.appendChild(item);
      }
    } catch (error) {
      status.textContent = `Clock observation unavailable: ${error.message}`;
    } finally {
      refresh.disabled = false;
    }
  });
});
