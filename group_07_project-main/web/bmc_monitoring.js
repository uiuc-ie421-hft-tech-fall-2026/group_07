// Polyline points for a small trend chart. Gaps (null) are skipped; a flat
// series is drawn through the middle rather than along an edge.
function sparklinePoints(values, width, height) {
  if (!Array.isArray(values) || values.length < 2) return "";
  const numeric = values.filter((value) => typeof value === "number" && Number.isFinite(value));
  if (numeric.length < 2) return "";
  const low = Math.min(...numeric);
  const high = Math.max(...numeric);
  const step = width / (values.length - 1);
  const points = [];
  values.forEach((value, index) => {
    if (typeof value !== "number" || !Number.isFinite(value)) return;
    const y = high === low ? height / 2 : height - 1 - ((value - low) / (high - low)) * (height - 2);
    points.push(`${(index * step).toFixed(1)},${y.toFixed(1)}`);
  });
  return points.join(" ");
}

// "41–78 C over 60 min" for a sensor's recent readings, or "" without enough data.
function trendSummary(series, intervalSeconds) {
  const values = Array.isArray(series?.values)
    ? series.values.filter((value) => typeof value === "number" && Number.isFinite(value)) : [];
  if (values.length < 2) return "";
  const minutes = Math.max(1, Math.round((series.values.length - 1) * (intervalSeconds || 30) / 60));
  const unit = typeof series.unit === "string" && series.unit ? ` ${series.unit}` : "";
  return `${Math.min(...values)}–${Math.max(...values)}${unit} over ${minutes} min`;
}

function dimmTemperatureSensors(sensors) {
  if (!Array.isArray(sensors)) return [];
  return sensors.filter((sensor) => {
    const name = typeof sensor?.name === "string" ? sensor.name : "";
    const locator = typeof sensor?.locator === "string" ? sensor.locator : "";
    const unit = typeof sensor?.unit === "string" ? sensor.unit.toLowerCase() : "";
    return /(?:^|[^A-Z0-9])DIMM[_\s-]*(?:[A-Z]+[0-9]+|[0-9]+)\b/i.test(`${name} ${locator}`) &&
      (unit === "c" || unit === "°c" || unit === "cel" || unit === "celsius") &&
      typeof sensor.value === "number" && Number.isFinite(sensor.value);
  }).sort((a, b) => b.value - a.value);
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", async () => {
  const tab = document.querySelector('[data-tab-button="monitoring"]');
  const healthText = document.getElementById("bmc-health");
  const sensorsList = document.getElementById("bmc-sensors");
  const dimmList = document.getElementById("bmc-dimm-temps");
  const eventsList = document.getElementById("bmc-events");
  if (!tab || !healthText || !sensorsList || !eventsList) return;
  let ipmiServer = null;

  // poll.js (absent in unit tests): shared load-time reads, hidden-tab pause, performance mode.
  const poll = typeof kvmPoll !== "undefined" ? kvmPoll : null;
  async function getJson(path) {
    if (poll && (path === "/api/capabilities" || path === "/hub/api/fleet")) return poll.getJson(path);
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  // What this view reads: the verified BMC (true), the one IPMI server the hub watches (true, with
  // ipmiServer set) or nothing (false); null while the hub has not answered.
  function targetFrom(capabilities, fleet) {
    if (!capabilities) return null;
    if (capabilities.bmc === true) return true;
    if (!fleet) return null;
    if (!Array.isArray(fleet.servers) || fleet.servers.length !== 1 || !fleet.servers[0].name) return false;
    ipmiServer = fleet.servers[0].name;
    return true;
  }

  let found = null;
  try {
    const capabilities = await getJson("/api/capabilities");
    found = targetFrom(capabilities, capabilities?.bmc === true ? null : await getJson("/hub/api/fleet"));
  } catch (error) {
    // A failed check is not an answer: take it from the console's status poll, which keeps asking.
    found = await new Promise((resolve) => {
      let done = false;
      document.addEventListener("console:status", (event) => {
        const answer = done ? null : targetFrom(event.detail?.capabilities, event.detail?.fleet);
        if (answer === null) return;
        done = true;
        resolve(answer);
      });
    });
  }
  if (!found) return;
  tab.hidden = false;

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

  // Always returns a node so the row keeps its columns when there is no trend yet.
  function trendNode(series, intervalSeconds) {
    const points = sparklinePoints(series?.values, 72, 18);
    if (!points || typeof document.createElementNS !== "function") return part("sensor-trend", "");
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "sensor-trend");
    svg.setAttribute("viewBox", "0 0 72 18");
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", trendSummary(series, intervalSeconds));
    const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
    title.textContent = trendSummary(series, intervalSeconds);
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("points", points);
    svg.append(title, line);
    return svg;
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

  // Poll only while the BMC tab is on screen, refetch trends no faster than the
  // sidecar records them, and leave lists alone when their data is unchanged.
  const HISTORY_EVERY_MS = 30000;
  let history = null;
  let historyAt = 0;
  let rendered = {};
  let busy = false;

  function shown() {
    if (poll) return poll.panelShown("monitoring");
    const panel = document.querySelector('[data-panel-tab="monitoring"]');
    return !document.hidden && (!panel || !panel.hidden);
  }

  // The console's status poll reads /hub/api/fleet every 15 s; reuse that copy while it is fresh
  // rather than fetch it again for the health line.
  let statusFleet = null;
  let statusFleetAt = 0;
  document.addEventListener("console:status", (event) => {
    const fleet = event.detail?.fleet;
    if (fleet && fleet !== statusFleet) { statusFleet = fleet; statusFleetAt = Date.now(); }
  });
  function latestFleet() {
    return statusFleet && Date.now() - statusFleetAt < 20000 ? Promise.resolve(statusFleet) : getJson("/hub/api/fleet");
  }

  function changed(key, value) {
    const signature = JSON.stringify(value) ?? "";
    if (rendered[key] === signature) return false;
    rendered[key] = signature;
    return true;
  }

  async function refresh() {
    if (busy || !shown()) return;
    busy = true;
    try {
      const wantHistory = !ipmiServer && Date.now() - historyAt >= HISTORY_EVERY_MS;
      const [health, sensors, events, freshHistory] = ipmiServer ? await Promise.all([
        latestFleet().then((fleet) => {
          const server = fleet.servers?.find((entry) => entry.name === ipmiServer);
          return { reachable: Boolean(server && server.state !== "unreachable" && server.state !== "unknown"),
            stale: !server?.checked_epoch || Date.now() / 1000 - server.checked_epoch > 300,
            observed_at: server?.checked || "never", power: { state: server?.power || "unknown" } };
        }),
        getJson(`/hub/api/bmc/${encodeURIComponent(ipmiServer)}/sensors`),
        getJson(`/hub/api/bmc/${encodeURIComponent(ipmiServer)}/events`),
        null,
      ]) : await Promise.all([
        getJson("/api/bmc/health"), getJson("/api/bmc/sensors"), getJson("/api/bmc/events"),
        wantHistory ? getJson("/api/bmc/history").catch(() => null) : history,  // trends are optional
      ]);
      if (wantHistory) { history = freshHistory; historyAt = Date.now(); }
      const trends = new Map((Array.isArray(history?.series) ? history.series : [])
        .filter((series) => series && typeof series.id === "string").map((series) => [series.id, series]));
      const freshness = health.stale ? "stale" : "current";
      const observed = typeof health.observed_at === "string" ? health.observed_at : "never";
      const power = typeof health.power?.state === "string" ? health.power.state : "unknown";
      const firmware = typeof health.firmwareVersion === "string" ? ` · firmware ${health.firmwareVersion}` : "";
      healthText.textContent = `BMC ${health.reachable ? "reachable" : "unavailable"} · ${freshness} · observed ${observed} · power ${power}${firmware}`;
      healthText.dataset.tone = health.reachable && !health.stale ? "ok" : health.reachable ? "warn" : "fault";
      if (changed("sensors", [sensors.sensors, history])) {
        if (dimmList) renderList(dimmList, dimmTemperatureSensors(sensors.sensors), (item, sensor) => {
          item.dataset.tone = toneFor(sensor.status);
          const label = sensor.locator && sensor.locator !== sensor.name
            ? `${sensor.locator} · ${sensor.name || "Temperature"}` : sensor.name;
          item.append(part("sensor-name", label), part("sensor-trend", ""),
                      part("sensor-value", `${sensor.value} ${sensor.unit}`),
                      part("sensor-state", sensor.status || "unknown"));
        }, "No individual DIMM temperature sensors reported by this BMC.");
        renderList(sensorsList, sensors.sensors, (item, sensor) => {
        const name = sensor?.name || sensor?.id || "Unknown sensor";
        const value = typeof sensor?.value === "number" ? `${sensor.value} ${sensor.unit || ""}`.trim() : "—";
        const state = typeof sensor?.status === "string" && sensor.status ? sensor.status : "unknown";
        item.dataset.tone = toneFor(state);
        item.append(part("sensor-name", name), trendNode(trends.get(sensor?.id), history?.interval_s),
                    part("sensor-value", value), part("sensor-state", state));
      }, "No sensor readings available.");
      }
      const records = ipmiServer ? (events.events || []).map((event) => ({
        ts: [event.date, event.time].filter(Boolean).join(" "),
        severity: /non-critical|warn/i.test(event.event || "") ? "warning"
          : /crit|fail|fatal/i.test(event.event || "") ? "critical" : "unknown",
        message: [event.sensor, event.event].filter(Boolean).join(": "),
      })) : events.events;
      if (changed("events", records)) renderList(eventsList, records, (item, event) => {
        const severity = typeof event?.severity === "string" && event.severity ? event.severity : "unknown";
        item.dataset.tone = toneFor(severity);
        item.append(part("record-meta", `${event?.ts || "Time unavailable"} · ${severity}`),
                    part("record-title", event?.message || "No message"));
      }, "No events available.");
    } catch (error) {
      healthText.textContent = `BMC monitoring unavailable: ${error.message}`;
      healthText.dataset.tone = "fault";
      sensorsList.replaceChildren();
      if (dimmList) dimmList.replaceChildren();
      eventsList.replaceChildren();
      rendered = {};
    } finally {
      busy = false;
    }
  }

  document.addEventListener("console:tab", (event) => { if (event.detail === "monitoring") refresh(); });
  document.addEventListener("visibilitychange", refresh);
  refresh();
  // Paused (no timer) while the BMC tab is off screen; the events above refresh it when it returns.
  if (poll) poll.every(ipmiServer ? 30000 : 5000, refresh, { when: shown, wakeOn: ["console:tab", "rack:view"] });
  else setInterval(refresh, ipmiServer ? 30000 : 5000);
});
