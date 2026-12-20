// Present imported PTP device discovery without inferring synchronization.

// Order imported clock observations for display: newest capture first, each entry carrying the
// machine, source and capture time it was recorded under. A target whose PTP devices were
// unavailable (none discovered, or the observation failed) is rendered as unavailable — never as
// a measured offset of zero, because nothing here measures an offset at all: discovery is not
// synchronization. Entries from different targets or sources are listed, never merged.
function orderClockHistory(observations) {
  const isObject = (value) => value !== null && typeof value === "object" && !Array.isArray(value);
  const entries = (Array.isArray(observations) ? observations : []).filter(
    (observation) => isObject(observation) && typeof observation.machine_id === "string" &&
                     typeof observation.observed_at === "string" && observation.source === "linux_ptp_sysfs");
  entries.sort((a, b) => a.observed_at < b.observed_at ? 1 : a.observed_at > b.observed_at ? -1 : 0);
  return entries.slice(0, 20).map((observation) => {
    const clocks = Array.isArray(observation.clocks) ? observation.clocks : [];
    return {
      machine_id: observation.machine_id,
      source: observation.source,
      observed_at: observation.observed_at,
      recorded_by: typeof observation.recorded_by === "string" ? observation.recorded_by : null,
      state: clocks.length === 0 ? "unavailable" : "discovered",
      devices: clocks.length,
      // No offset, drift or synchronization state exists in this data; the UI must not invent one.
      measured: null,
    };
  });
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { orderClockHistory };
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => {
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
      const via = record.transport === "rescue_iscsi" ? " · iSCSI transfer" :
        record.transport === "rescue_nfs" || record.recorded_by === "rescue_nfs" ? " · NFS" : "";
      const clocks = Array.isArray(record.clocks) ? record.clocks.slice(0, 16) : [];
      status.textContent = `${record.machine_id || "Unknown target"} · ${record.observed_at || "time unknown"}${via} · ` +
        `${clocks.length} PTP device(s) discovered. Synchronization, offset, and drift are unmeasured.`;
      for (const clock of clocks) {
        const item = document.createElement("li");
        item.textContent = `${clock.id || "PTP device"}${clock.name ? ` · ${clock.name}` : ""}`;
        list.appendChild(item);
      }
      // The short ordered history: each sample keeps its own machine, source and capture time.
      // Newest first; an observation without devices is unavailable, never a measured zero.
      try {
        const historyResponse = await fetch("/api/diagnostics/clock/history", { credentials: "same-origin" });
        if (historyResponse.ok) {
          const data = await historyResponse.json();
          const entries = orderClockHistory(data && data.observations);
          if (entries.length > 1) {
            const heading = document.createElement("li");
            heading.textContent = "History (newest first; discovery is not synchronization):";
            list.appendChild(heading);
            for (const entry of entries) {
              const item = document.createElement("li");
              const transport = entry.recorded_by ? ` · ${entry.recorded_by === "rescue_block" ? "block handoff" : "NFS import"}` : "";
              item.textContent = `${entry.machine_id} · ${entry.observed_at}${transport}: ` +
                (entry.state === "unavailable" ? "PTP unavailable — nothing measured"
                                               : `${entry.devices} device(s) discovered, synchronization unmeasured`);
              list.appendChild(item);
            }
          }
        }
      } catch {
        // History is supplementary; the latest observation above already answered.
      }
    } catch (error) {
      status.textContent = `Clock observation unavailable: ${error.message}`;
    } finally {
      refresh.disabled = false;
    }
  });
});
