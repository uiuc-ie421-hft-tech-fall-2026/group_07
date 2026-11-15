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

  refresh.addEventListener("click", loadAudit);
  loadAudit();
  setInterval(() => {
    if (!document.hidden) loadAudit();
  }, 15000);
});
