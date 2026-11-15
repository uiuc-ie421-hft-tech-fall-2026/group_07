document.addEventListener("DOMContentLoaded", async () => {
  const tab = document.querySelector('[data-tab-button="monitoring"]');
  const healthText = document.getElementById("bmc-health");
  const sensorsList = document.getElementById("bmc-sensors");
  const eventsList = document.getElementById("bmc-events");
  if (!tab || !healthText || !sensorsList || !eventsList) return;

  async function getJson(path) {
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  try {
    const capabilities = await getJson("/api/capabilities");
    if (capabilities?.bmc !== true) return;
    tab.hidden = false;
  } catch (error) {
    return;
  }

  function renderList(list, entries, format, empty) {
    list.replaceChildren();
    if (!Array.isArray(entries) || entries.length === 0) {
      const item = document.createElement("li");
      item.textContent = empty;
      list.appendChild(item);
      return;
    }
    for (const entry of entries) {
      const item = document.createElement("li");
      item.textContent = format(entry);
      list.appendChild(item);
    }
  }

  async function refresh() {
    try {
      const [health, sensors, events] = await Promise.all([
        getJson("/api/bmc/health"), getJson("/api/bmc/sensors"), getJson("/api/bmc/events"),
      ]);
      const freshness = health.stale ? "stale" : "current";
      const observed = typeof health.observed_at === "string" ? health.observed_at : "never";
      const power = typeof health.power?.state === "string" ? health.power.state : "unknown";
      healthText.textContent = `BMC ${health.reachable ? "reachable" : "unavailable"} · ${freshness} · observed ${observed} · power ${power}`;
      renderList(sensorsList, sensors.sensors, (sensor) => {
        const name = sensor?.name || sensor?.id || "Unknown sensor";
        const value = typeof sensor?.value === "number" ? `${sensor.value} ${sensor.unit || ""}` : "value unavailable";
        return `${name}: ${value} · ${sensor?.status || "unknown"}`;
      }, "No sensor readings available.");
      renderList(eventsList, events.events, (event) =>
        `${event?.ts || "Time unavailable"} · ${event?.severity || "unknown"} · ${event?.message || "No message"}`,
      "No events available.");
    } catch (error) {
      healthText.textContent = `BMC monitoring unavailable: ${error.message}`;
      sensorsList.replaceChildren();
      eventsList.replaceChildren();
    }
  }

  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
});
