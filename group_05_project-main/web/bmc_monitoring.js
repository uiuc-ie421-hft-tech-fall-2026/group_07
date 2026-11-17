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

  function toneFor(value) {
    const text = typeof value === "string" ? value.toLowerCase() : "";
    if (text === "ok" || text === "enabled" || text === "normal") return "ok";
    if (text.includes("crit") || text.includes("fail") || text.includes("fatal") || text === "error") return "fault";
    if (text.includes("warn") || text.includes("degrad")) return "warn";
    return "unknown";
  }

  function part(className, text) {
    const node = document.createElement("span");
    node.className = className;
    node.textContent = text;
    return node;
  }

  function renderList(list, entries, build, empty) {
    list.replaceChildren();
    if (!Array.isArray(entries) || entries.length === 0) {
      const item = document.createElement("li");
      item.textContent = empty;
      list.appendChild(item);
      return;
    }
    for (const entry of entries) {
      const item = document.createElement("li");
      build(item, entry);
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
      const firmware = typeof health.firmwareVersion === "string" ? ` · firmware ${health.firmwareVersion}` : "";
      healthText.textContent = `BMC ${health.reachable ? "reachable" : "unavailable"} · ${freshness} · observed ${observed} · power ${power}${firmware}`;
      healthText.dataset.tone = health.reachable && !health.stale ? "ok" : health.reachable ? "warn" : "fault";
      renderList(sensorsList, sensors.sensors, (item, sensor) => {
        const name = sensor?.name || sensor?.id || "Unknown sensor";
        const value = typeof sensor?.value === "number" ? `${sensor.value} ${sensor.unit || ""}`.trim() : "—";
        const state = typeof sensor?.status === "string" && sensor.status ? sensor.status : "unknown";
        item.dataset.tone = toneFor(state);
        item.append(part("sensor-name", name), part("sensor-value", value), part("sensor-state", state));
      }, "No sensor readings available.");
      renderList(eventsList, events.events, (item, event) => {
        const severity = typeof event?.severity === "string" && event.severity ? event.severity : "unknown";
        item.dataset.tone = toneFor(severity);
        item.append(part("record-meta", `${event?.ts || "Time unavailable"} · ${severity}`),
                    part("record-title", event?.message || "No message"));
      }, "No events available.");
    } catch (error) {
      healthText.textContent = `BMC monitoring unavailable: ${error.message}`;
      healthText.dataset.tone = "fault";
      sensorsList.replaceChildren();
      eventsList.replaceChildren();
    }
  }

  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 5000);
});
