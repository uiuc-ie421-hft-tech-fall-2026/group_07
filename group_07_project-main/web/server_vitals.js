// Compact, honest server vitals summary shared by the Servers page (servers.html)
// and the console Overview panel (index.html).
//
// Rules:
// - Never fabricate telemetry or borrow Hub CPU/RAM/storage for a target server.
// - Format target utilization as "used / max" when reported; never add a redundant
//   total row alongside it. Show "Not reported" when no source exposes a metric.
// - Compare temperatures strictly in Celsius; apply the browser's display unit
//   preference (°C default / °F imperial via ui_prefs.js) at render time only.
// - Do not duplicate the power status dot or BMC reachability/poll age in Overview.
(function (root) {
  "use strict";

  const CELSIUS_UNITS = new Set(["c", "°c", "cel", "celsius", "deg c", "degrees c", "degc"]);
  const DEFAULT_STALE_S = 300;
  const MIB = 1024 * 1024;
  const GIB = 1024 * 1024 * 1024;
  const TIB = 1024 * 1024 * 1024 * 1024;

  function isFiniteNumber(value) {
    return typeof value === "number" && Number.isFinite(value);
  }

  function isCelsiusUnit(unit) {
    if (typeof unit !== "string") return false;
    return CELSIUS_UNITS.has(unit.trim().toLowerCase());
  }

  function cleanText(value) {
    return typeof value === "string" && value.trim() ? value.trim() : null;
  }

  function parseEpochS(value) {
    if (isFiniteNumber(value) && value > 0) return value;
    if (typeof value === "string" && value.trim()) {
      const parsed = Date.parse(value);
      if (isFiniteNumber(parsed) && parsed > 0) return parsed / 1000;
    }
    return null;
  }

  function formatAgeS(ageS) {
    if (!isFiniteNumber(ageS)) return "";
    if (ageS < 0) return "future timestamp";
    if (ageS < 45) return "just now";
    if (ageS < 3600) return Math.round(ageS / 60) + " min ago";
    if (ageS < 86400) return Math.round(ageS / 3600) + " h ago";
    return Math.round(ageS / 86400) + " d ago";
  }

  function resolveTempUnit(unit) {
    if (typeof unit === "string") {
      const upper = unit.trim().toUpperCase();
      return upper === "F" || upper === "°F" ? "F" : "C";
    }
    const pref = root.uiPrefs && typeof root.uiPrefs.get === "function" ? root.uiPrefs.get("tempUnit") : "C";
    return pref === "F" ? "F" : "C";
  }

  function formatTempDisplay(valueC, unit) {
    if (!isFiniteNumber(valueC)) return "";
    const resolved = resolveTempUnit(unit);
    if (root.uiPrefs && typeof root.uiPrefs.formatTempC === "function") {
      return root.uiPrefs.formatTempC(valueC, resolved);
    }
    const converted = resolved === "F" ? (valueC * 9) / 5 + 32 : valueC;
    const rounded = Math.round(converted * 10) / 10;
    const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
    return text + (resolved === "F" ? " °F" : " °C");
  }

  function formatBytesPair(usedBytes, totalBytes) {
    if (!isFiniteNumber(usedBytes) || !isFiniteNumber(totalBytes) || usedBytes < 0 || totalBytes <= 0) {
      return null;
    }
    let scale = 1;
    let unit = "B";
    if (totalBytes >= TIB) { scale = TIB; unit = "TiB"; }
    else if (totalBytes >= GIB) { scale = GIB; unit = "GiB"; }
    else if (totalBytes >= MIB) { scale = MIB; unit = "MiB"; }
    const fmt = (val) => {
      const scaled = val / scale;
      return scale === 1 ? String(Math.round(scaled)) : (Math.round(scaled * 10) / 10).toFixed(scaled >= 100 ? 0 : 1);
    };
    const pct = Math.round((usedBytes / totalBytes) * 100);
    return fmt(usedBytes) + " / " + fmt(totalBytes) + " " + unit + " (" + pct + "%)";
  }

  function formatUsageMetric(metric) {
    if (!metric || typeof metric !== "object" || Array.isArray(metric)) return null;
    if (isFiniteNumber(metric.used_bytes) && isFiniteNumber(metric.total_bytes)) {
      return formatBytesPair(metric.used_bytes, metric.total_bytes);
    }
    const used = metric.used;
    const max = metric.max;
    if (isFiniteNumber(used) && isFiniteNumber(max) && used >= 0 && max > 0) {
      const unit = cleanText(metric.unit);
      const pct = Math.round((used / max) * 100);
      const fmtNum = (n) => (Number.isInteger(n) ? String(n) : String(Math.round(n * 10) / 10));
      return fmtNum(used) + " / " + fmtNum(max) + (unit ? " " + unit : "") + " (" + pct + "%)";
    }
    if (isFiniteNumber(metric.percent) && metric.percent >= 0 && metric.percent <= 100) {
      const pct = Math.round(metric.percent * 10) / 10;
      return (Number.isInteger(pct) ? String(pct) : pct.toFixed(1)) + "%";
    }
    return null;
  }

  function formatUptime(value) {
    if (isFiniteNumber(value) && value >= 0) {
      const total = Math.floor(value);
      const days = Math.floor(total / 86400);
      const hours = Math.floor((total % 86400) / 3600);
      const mins = Math.floor((total % 3600) / 60);
      if (days > 0) return days + "d " + hours + "h " + mins + "m";
      if (hours > 0) return hours + "h " + mins + "m";
      if (mins > 0) return mins + "m";
      return "< 1m";
    }
    return cleanText(value);
  }

  function tempToneForStatus(status) {
    const text = typeof status === "string" ? status.toLowerCase() : "";
    if (text.includes("crit") || text.includes("fail") || text.includes("fatal") || text === "error") return "fault";
    if (text.includes("warn") || text.includes("degrad")) return "warn";
    if (text === "ok" || text === "normal") return "ok";
    return "unknown";
  }

  // Pick the hottest valid Celsius temperature reading.
  // - Raw sensor lists MUST carry an explicit Celsius unit (non-Celsius readings such as °F/K are ignored).
  // - Fleet `server.hottest` ({name, value}) from server_overview omits unit when filtered to Celsius;
  //   if it does include `unit`, that unit must be Celsius.
  function selectHottestTemp(server, options) {
    const opts = options || {};
    const nowS = isFiniteNumber(opts.nowS) ? opts.nowS : Date.now() / 1000;
    const staleAfterS = isFiniteNumber(opts.pollSeconds) && opts.pollSeconds > 0
      ? Math.max(DEFAULT_STALE_S, opts.pollSeconds * 2.5)
      : DEFAULT_STALE_S;

    const rawSensors = Array.isArray(opts.sensors) ? opts.sensors
      : (server && Array.isArray(server.sensors) ? server.sensors : null);

    let chosen = null;
    if (rawSensors) {
      for (const sensor of rawSensors) {
        if (!sensor || typeof sensor !== "object") continue;
        const label = cleanText(sensor.name) || cleanText(sensor.id);
        if (!label) continue;
        if (!isFiniteNumber(sensor.value)) continue;
        if (!isCelsiusUnit(sensor.unit)) continue;
        const status = cleanText(sensor.status);
        if (status && status.toLowerCase() === "unavailable") continue;
        if (!chosen || sensor.value > chosen.valueC) {
          chosen = {
            name: label,
            valueC: sensor.value,
            status: status || null,
            observedAt: sensor.observed_at || opts.observedAt || (server && server.checked_epoch) || (server && server.checked) || null,
            explicitStale: sensor.stale === true,
          };
        }
      }
    } else if (server && server.hottest && typeof server.hottest === "object") {
      const hottest = server.hottest;
      const label = cleanText(hottest.name) || cleanText(hottest.id);
      const unitPresent = hottest.unit !== undefined && hottest.unit !== null && String(hottest.unit).trim() !== "";
      const unitOk = !unitPresent || isCelsiusUnit(hottest.unit);
      if (label && isFiniteNumber(hottest.value) && unitOk) {
        chosen = {
          name: label,
          valueC: hottest.value,
          status: cleanText(hottest.status),
          observedAt: hottest.observed_at || opts.observedAt || server.checked_epoch || server.checked || null,
          explicitStale: hottest.stale === true,
        };
      }
    }

    if (!chosen) return null;
    const epoch = parseEpochS(chosen.observedAt);
    const ageS = epoch === null ? null : Math.round(nowS - epoch);
    const future = ageS !== null && ageS < -30;
    const stale = Boolean(opts.stale === true || chosen.explicitStale || future || (ageS !== null && ageS > staleAfterS));
    const ageText = ageS === null ? "" : formatAgeS(future ? -1 : Math.max(0, ageS));
    return {
      name: chosen.name,
      valueC: chosen.valueC,
      unit: "C",
      status: chosen.status,
      observedAt: chosen.observedAt,
      ageS,
      ageText,
      stale,
    };
  }

  function extractOsName(server, options) {
    const opts = options || {};
    const candidates = [
      server && server.os_name,
      server && server.os && typeof server.os === "object"
        ? [cleanText(server.os.pretty_name || server.os.name), cleanText(server.os.version)].filter(Boolean).join(" ")
        : (server && server.os),
      opts.inventoryMachine && opts.inventoryMachine.os && typeof opts.inventoryMachine.os === "object"
        ? [cleanText(opts.inventoryMachine.os.pretty_name || opts.inventoryMachine.os.name),
          cleanText(opts.inventoryMachine.os.version)].filter(Boolean).join(" ")
        : null,
    ];
    for (const candidate of candidates) {
      const cleaned = cleanText(candidate);
      if (cleaned) return cleaned;
    }
    return null;
  }

  function formatOsCheck(monitorEntry) {
    if (!monitorEntry || typeof monitorEntry !== "object") {
      return { value: "Not configured", detail: "", tone: "unknown" };
    }
    const checkSpec = cleanText(monitorEntry.os_check);
    const last = monitorEntry.last_check && typeof monitorEntry.last_check === "object" ? monitorEntry.last_check : null;
    const latency = last && isFiniteNumber(last.latency_ms) && last.latency_ms >= 0
      ? Math.round(last.latency_ms) + " ms" : null;
    if (!last) {
      return { value: "Pending", detail: checkSpec ? "Check: " + checkSpec : "", tone: "unknown" };
    }
    if (last.ok === true) {
      return {
        value: latency ? "OK · " + latency : "OK",
        detail: [checkSpec, cleanText(last.detail)].filter(Boolean).join(" · "),
        tone: "ok",
      };
    }
    if (last.ok === false) {
      return {
        value: latency ? "Failed · " + latency : "Failed",
        detail: [checkSpec, cleanText(last.detail)].filter(Boolean).join(" · "),
        tone: "fault",
      };
    }
    return {
      value: "Unknown",
      detail: [checkSpec, cleanText(last.detail)].filter(Boolean).join(" · "),
      tone: "warn",
    };
  }

  function hubStorageVital(hubStorage, options) {
    if (!hubStorage || typeof hubStorage !== "object") return null;
    const capacity = hubStorage.capacity;
    if (!capacity || typeof capacity !== "object") return null;
    const formatted = formatBytesPair(capacity.used_bytes, capacity.total_bytes);
    if (!formatted) return null;
    const opts = options || {};
    const nowS = isFiniteNumber(opts.nowS) ? opts.nowS : Date.now() / 1000;
    const maxAgeS = isFiniteNumber(hubStorage.max_age_seconds) && hubStorage.max_age_seconds > 0
      ? hubStorage.max_age_seconds : DEFAULT_STALE_S;
    const collected = parseEpochS(hubStorage.collected_at_unix);
    const ageS = collected === null ? null : Math.round(nowS - collected);
    const stale = collected === null || ageS < -30 || ageS > maxAgeS;
    const state = cleanText(capacity.state);
    const tone = state === "critical" || state === "full" ? "fault"
      : state === "warning" || state === "missing" || stale ? "warn"
      : state === "ok" ? "ok" : "unknown";
    const details = ["Hub disk"];
    if (ageS !== null) details.push(formatAgeS(ageS < -30 ? -1 : Math.max(0, ageS)));
    return {
      id: "hub-storage",
      label: "Hub storage",
      value: formatted,
      detail: details.join(" · "),
      tone,
      badge: stale ? "Hub · stale" : "Hub",
      badgeTone: stale ? "warn" : "hub",
    };
  }

  // Build the ordered, non-redundant list of vitals items for one target server.
  // Intentionally omits the power dot and BMC reachability/poll age.
  function serverVitalsModel(server, options) {
    const opts = options || {};
    const unit = resolveTempUnit(opts.tempUnit);
    const usage = (server && (server.usage || server.telemetry)) || {};
    const hasExporter = usage.source === "node_exporter";
    const usageStale = hasExporter && usage.stale === true;
    const usageError = hasExporter ? cleanText(usage.error) : null;
    const usageBadge = usageStale ? "stale" : "";
    const usageBadgeTone = usageStale ? "warn" : "unknown";
    const missingDetail = (isCpu) => {
      if (!hasExporter) return "No OS agent";
      if (usageError) return usageError;
      return isCpu ? "Waiting for next sample" : "Not in exporter output";
    };
    const items = [];

    const cpu = formatUsageMetric(usage.cpu || (server && server.cpu_usage));
    items.push({
      id: "cpu",
      label: "CPU usage",
      value: cpu || (hasExporter && !usageError ? "Pending" : "Not reported"),
      detail: cpu ? "" : missingDetail(true),
      tone: cpu ? (usageStale ? "warn" : "ok") : (usageError ? "warn" : "unknown"),
      badge: cpu ? usageBadge : "",
      badgeTone: usageBadgeTone,
    });

    const mem = formatUsageMetric(usage.memory || (server && server.memory_usage));
    items.push({
      id: "memory",
      label: "Memory usage",
      value: mem || "Not reported",
      detail: mem ? "" : missingDetail(false),
      tone: mem ? (usageStale ? "warn" : "ok") : (usageError ? "warn" : "unknown"),
      badge: mem ? usageBadge : "",
      badgeTone: usageBadgeTone,
    });

    const storage = formatUsageMetric(usage.storage || (server && server.storage_usage));
    items.push({
      id: "storage",
      label: "Storage usage",
      value: storage || "Not reported",
      detail: storage ? "" : missingDetail(false),
      tone: storage ? (usageStale ? "warn" : "ok") : (usageError ? "warn" : "unknown"),
      badge: storage ? usageBadge : "",
      badgeTone: usageBadgeTone,
    });

    const hottest = selectHottestTemp(server, opts);
    if (hottest) {
      const tempText = formatTempDisplay(hottest.valueC, unit);
      const detailParts = [hottest.name];
      if (hottest.ageText) detailParts.push(hottest.ageText);
      const statusTone = tempToneForStatus(hottest.status);
      const tone = statusTone === "fault" ? "fault"
        : statusTone === "warn" || hottest.stale ? "warn"
        : statusTone === "ok" ? "ok" : "unknown";
      items.push({
        id: "hottest",
        label: "Board hottest",
        value: tempText,
        detail: detailParts.join(" · "),
        tone,
        badge: hottest.stale ? "stale" : (hottest.status && hottest.status.toLowerCase() !== "ok" ? hottest.status : ""),
        badgeTone: statusTone === "fault" ? "fault" : (hottest.stale || statusTone === "warn" ? "warn" : "unknown"),
      });
    } else {
      items.push({
        id: "hottest",
        label: "Board hottest",
        value: "No temp reported",
        detail: "",
        tone: "unknown",
      });
    }

    const osName = extractOsName(server, opts);
    const monitorEntry = opts.recovery && opts.recovery.monitor && server && server.name
      ? opts.recovery.monitor[server.name]
      : (server && server.os_check && typeof server.os_check === "object" ? server.os_check
        : (server && typeof server.os_check === "string" ? { os_check: server.os_check } : null));
    const check = formatOsCheck(monitorEntry);
    const osDetailParts = ["OS check: " + check.value];
    if (check.detail) osDetailParts.push(check.detail);
    items.push({
      id: "os",
      label: "OS",
      value: osName || "Not reported",
      detail: osDetailParts.join(" · "),
      tone: check.tone !== "unknown" ? check.tone : (osName ? "ok" : "unknown"),
    });

    const uptime = formatUptime(
      usage.uptime_s !== undefined ? usage.uptime_s
        : (server && server.uptime_s !== undefined ? server.uptime_s : (server && server.uptime))
    );
    items.push({
      id: "uptime",
      label: "Uptime",
      value: uptime || "Not reported",
      detail: uptime ? "" : missingDetail(false),
      tone: uptime ? (usageStale ? "warn" : "ok") : (usageError ? "warn" : "unknown"),
      badge: uptime ? usageBadge : "",
      badgeTone: usageBadgeTone,
    });

    if (opts.hubStorage) {
      const hubItem = hubStorageVital(opts.hubStorage, opts);
      if (hubItem) items.push(hubItem);
    }

    return items;
  }

  function renderVitalsStrip(container, items) {
    if (!container || typeof document === "undefined") return;
    const list = Array.isArray(items) ? items : [];
    const nodes = list.map((item) => {
      const row = document.createElement("div");
      row.className = "vital-item";
      row.dataset.vital = item.id;
      row.dataset.tone = item.tone || "unknown";
      const term = document.createElement("dt");
      term.textContent = item.label;
      if (item.badge) {
        const badge = document.createElement("span");
        badge.className = "vital-badge";
        badge.dataset.tone = item.badgeTone || "unknown";
        badge.textContent = item.badge;
        term.appendChild(badge);
      }
      const data = document.createElement("dd");
      const value = document.createElement("strong");
      value.textContent = item.value;
      data.appendChild(value);
      if (item.detail) {
        const small = document.createElement("small");
        small.textContent = item.detail;
        data.appendChild(small);
      }
      row.appendChild(term);
      row.appendChild(data);
      return row;
    });
    container.replaceChildren(...nodes);
    container.hidden = nodes.length === 0;
  }

  const exported = {
    isCelsiusUnit,
    formatAgeS,
    formatBytesPair,
    formatUsageMetric,
    formatUptime,
    selectHottestTemp,
    extractOsName,
    formatOsCheck,
    hubStorageVital,
    serverVitalsModel,
    renderVitalsStrip,
  };
  root.kvmServerVitals = exported;
  if (typeof module !== "undefined" && module.exports) {
    module.exports = exported;
  }
})(typeof window !== "undefined" ? window : globalThis);
