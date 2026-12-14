// Surface BMC memory-related SEL entries for operator review. Never create a
// MemoryFinding from an event without a reviewed target and slot identity.
function memoryEventCandidates(events) {
  if (!Array.isArray(events)) return [];
  return events.filter((entry) => {
    if (!entry || typeof entry !== "object") return false;
    const description = [entry.sensor_type, entry.sensor, entry.event, entry.message]
      .filter((value) => typeof value === "string").join(" ");
    return /(?:^|[^a-z0-9])(?:memory|dimm|ecc)(?:$|[^a-z0-9])/i.test(description);
  }).slice(-50).reverse();
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => {
  const refresh = document.getElementById("memory-sel-refresh");
  const status = document.getElementById("memory-sel-status");
  const list = document.getElementById("memory-sel-events");
  if (!refresh || !status || !list) return;

  async function getJson(path) {
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  refresh.addEventListener("click", async () => {
    refresh.disabled = true;
    list.replaceChildren();
    status.textContent = "Reading BMC events…";
    status.dataset.tone = "unknown";
    try {
      const fleet = await getJson("/hub/api/fleet");
      const servers = Array.isArray(fleet?.servers) ? fleet.servers : [];
      if (servers.length !== 1 || typeof servers[0]?.name !== "string" || !servers[0].name) {
        throw new Error("This console needs exactly one named BMC target for event review");
      }
      const server = servers[0].name;
      const data = await getJson(`/hub/api/bmc/${encodeURIComponent(server)}/events`);
      const candidates = memoryEventCandidates(data?.events);
      for (const event of candidates) {
        const item = document.createElement("li");
        const when = document.createElement("span");
        when.className = "record-meta";
        when.textContent = [server, event.date, event.time].filter(Boolean).join(" · ");
        const description = document.createElement("span");
        description.className = "record-title";
        description.textContent = [event.sensor, event.event || event.message].filter(Boolean).join(": ");
        item.append(when, description);
        list.appendChild(item);
      }
      status.textContent = candidates.length
        ? `${candidates.length} BMC memory event candidate(s) for ${server}; review before recording a finding.`
        : `No BMC memory event candidates reported for ${server}. This does not establish memory health.`;
      status.dataset.tone = candidates.length ? "warn" : "unknown";
    } catch (error) {
      status.textContent = `BMC memory event review unavailable: ${error.message}`;
      status.dataset.tone = "fault";
    } finally {
      refresh.disabled = false;
    }
  });
});
