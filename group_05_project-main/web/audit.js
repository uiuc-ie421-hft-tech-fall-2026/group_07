document.addEventListener("DOMContentLoaded", () => {
  const list = document.getElementById("audit-list");
  const status = document.getElementById("audit-status");
  const refresh = document.getElementById("refresh-audit");
  if (!list || !status || !refresh) return;

  let loading = false;
  async function loadAudit() {
    if (loading) return;
    loading = true;
    refresh.disabled = true;
    status.textContent = "Loading activity…";
    try {
      const response = await fetch("/api/audit?limit=25", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const entries = await response.json();
      if (!Array.isArray(entries)) throw new Error("Unexpected audit response");
      list.replaceChildren();
      for (const entry of entries) {
        const item = document.createElement("li");
        item.className = "audit-entry";
        const time = document.createElement("time");
        const parsed = new Date(entry.ts);
        time.textContent = Number.isNaN(parsed.getTime()) ? "Time unavailable" : parsed.toLocaleString();
        if (!Number.isNaN(parsed.getTime())) time.dateTime = parsed.toISOString();
        const detail = document.createElement("span");
        const action = typeof entry.action === "string" ? entry.action : "Unknown action";
        const user = typeof entry.user === "string" ? entry.user : "Unknown user";
        const target = typeof entry.target === "string" && entry.target ? ` · ${entry.target}` : "";
        const result = typeof entry.result === "string" && entry.result ? ` · ${entry.result}` : "";
        detail.textContent = `${action} · ${user}${target}${result}`;
        item.append(time, detail);
        list.appendChild(item);
      }
      status.textContent = entries.length ? `${entries.length} recent actions` : "No actions recorded yet.";
    } catch (error) {
      list.replaceChildren();
      status.textContent = `Activity unavailable: ${error.message}`;
    } finally {
      loading = false;
      refresh.disabled = false;
    }
  }

  // Alerts the hub monitor raised and cleared, newest first.
  const alertHistory = document.getElementById("alert-history");
  const alertStatus = document.getElementById("alert-history-status");
  async function loadAlertHistory() {
    if (!alertHistory || !alertStatus) return;
    try {
      const response = await fetch("/api/alerts", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      const recent = Array.isArray(data?.recent) ? data.recent : [];
      alertHistory.replaceChildren();
      for (const event of recent.slice(0, 25)) {
        const item = document.createElement("li");
        item.dataset.tone = event?.event === "cleared" ? "ok" : event?.severity === "fault" ? "fault" : "warn";
        const time = document.createElement("time");
        time.textContent = typeof event?.at === "string" ? event.at : "Time unavailable";
        const detail = document.createElement("span");
        const verb = { raised: "Raised", escalated: "Escalated", reminder: "Reminder", cleared: "Cleared" }[event?.event] || "Event";
        detail.textContent = `${verb}: ${event?.title || "alert"}${event?.event === "cleared" ? "" : ` · ${event?.detail || ""}`}`;
        item.append(time, detail);
        alertHistory.appendChild(item);
      }
      alertStatus.textContent = data?.running !== true ? "The hub monitor is not running."
        : recent.length ? `${recent.length} recent alert event(s)` : "No alerts raised since the monitor started.";
    } catch (error) {
      alertHistory.replaceChildren();
      alertStatus.textContent = `Alert history unavailable: ${error.message}`;
    }
  }

  refresh.addEventListener("click", () => Promise.all([loadAudit(), loadAlertHistory()]));
  loadAlertHistory();
  setInterval(() => {
    if (!document.hidden) loadAlertHistory();
  }, 15000);
  loadAudit();
  setInterval(() => {
    if (!document.hidden) loadAudit();
  }, 15000);
});
