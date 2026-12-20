// Telemetry history graphs for the console Overview tab.
// Data: GET /hub/api/telemetry/<server> — series recorded by the hub itself from
// the node_exporter scraper and the fleet BMC sensor polls. Nothing is invented:
// gaps in polling are gaps in the lines, and an empty series renders as a note.
(function (root) {
  "use strict";

  const PALETTE = ["#4f8ef7", "#f77f4f", "#43c56e", "#c554f0", "#e8c33a", "#3ac5e8",
                   "#f75f8a", "#8ef74f", "#b08a5a", "#7a6ff0", "#54c5a0", "#e0e055"];

  function isPoint(point) {
    return Array.isArray(point) && point.length === 2 &&
           typeof point[0] === "number" && typeof point[1] === "number" &&
           Number.isFinite(point[0]) && Number.isFinite(point[1]);
  }

  // Group the API payload into the three charts: OS vitals (%), temperatures, fans.
  // Pure data shaping, separately testable from canvas drawing.
  function groupSeries(payload) {
    const series = (payload && payload.series) || {};
    const groups = { os: [], temps: [], fans: [] };
    for (const name of Object.keys(series).sort()) {
      if (!Array.isArray(series[name])) continue;
      const points = series[name].filter(isPoint);
      if (!points.length) continue;
      const entry = { name, points };
      if (name === "cpu.percent" || name === "mem.percent" || name === "disk.percent") {
        entry.label = name.replace(".percent", "");
        groups.os.push(entry);
      } else if (name.startsWith("temp.")) {
        entry.label = name.slice(5);
        groups.temps.push(entry);
      } else if (name.startsWith("fan.")) {
        entry.label = name.slice(4);
        groups.fans.push(entry);
      }
    }
    return groups;
  }

  function extent(seriesList) {
    let tMin = Infinity, tMax = -Infinity, vMin = Infinity, vMax = -Infinity;
    for (const s of seriesList) {
      for (const [t, v] of s.points) {
        if (t < tMin) tMin = t;
        if (t > tMax) tMax = t;
        if (v < vMin) vMin = v;
        if (v > vMax) vMax = v;
      }
    }
    return { tMin, tMax, vMin, vMax };
  }

  function formatClock(epochS) {
    const d = new Date(epochS * 1000);
    const hh = String(d.getHours()).padStart(2, "0");
    const mm = String(d.getMinutes()).padStart(2, "0");
    return `${hh}:${mm}`;
  }

  // One multi-series line chart on a canvas. Percent charts pin 0..100; others
  // autoscale with a small margin. Gaps in a series larger than 6x the median
  // step break the line instead of bridging over missing time.
  function drawChart(canvas, seriesList, options) {
    const opts = options || {};
    const ctx = canvas.getContext && canvas.getContext("2d");
    if (!ctx) return false;
    const width = canvas.width, height = canvas.height;
    const padL = 8, padR = 8, padT = 8, padB = 16;
    ctx.clearRect(0, 0, width, height);
    if (!seriesList.length) return false;
    const ex = extent(seriesList);
    if (!Number.isFinite(ex.tMin) || ex.tMax <= ex.tMin) return false;
    let vLo = opts.fixedMin != null ? opts.fixedMin : ex.vMin;
    let vHi = opts.fixedMax != null ? opts.fixedMax : ex.vMax;
    if (opts.fixedMin == null || opts.fixedMax == null) {
      const margin = Math.max((vHi - vLo) * 0.1, 1);
      if (opts.fixedMin == null) vLo -= margin;
      if (opts.fixedMax == null) vHi += margin;
    }
    if (vHi <= vLo) vHi = vLo + 1;
    const span = ex.tMax - ex.tMin;
    const x = (t) => padL + ((t - ex.tMin) / span) * (width - padL - padR);
    const y = (v) => padT + (1 - (v - vLo) / (vHi - vLo)) * (height - padT - padB);

    seriesList.forEach((s, index) => {
      // median step for gap detection
      const steps = [];
      for (let i = 1; i < s.points.length; i++) steps.push(s.points[i][0] - s.points[i - 1][0]);
      steps.sort((a, b) => a - b);
      const median = steps.length ? steps[Math.floor(steps.length / 2)] : span;
      const gap = Math.max(median * 6, 1);
      ctx.strokeStyle = PALETTE[index % PALETTE.length];
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      let pen = false;
      let prevT = null;
      for (const [t, v] of s.points) {
        if (pen && prevT !== null && t - prevT > gap) pen = false;
        if (pen) ctx.lineTo(x(t), y(v));
        else { ctx.moveTo(x(t), y(v)); pen = true; }
        prevT = t;
      }
      ctx.stroke();
    });

    ctx.fillStyle = "rgba(150,150,150,0.9)";
    ctx.font = "10px sans-serif";
    ctx.textBaseline = "top";
    ctx.textAlign = "left";
    ctx.fillText(formatClock(ex.tMin), padL, height - padB + 4);
    ctx.textAlign = "right";
    ctx.fillText(formatClock(ex.tMax), width - padR, height - padB + 4);
    ctx.fillText(String(Math.round(vHi * 10) / 10), width - padR, padT);
    return true;
  }

  function chartBlock(title, unit, seriesList, options) {
    const wrap = document.createElement("div");
    wrap.className = "telemetry-chart";
    const head = document.createElement("div");
    head.className = "telemetry-chart-head";
    const h = document.createElement("h4");
    h.textContent = title + (unit ? ` (${unit})` : "");
    head.appendChild(h);
    const legend = document.createElement("div");
    legend.className = "telemetry-legend";
    seriesList.forEach((s, index) => {
      const chip = document.createElement("span");
      chip.className = "telemetry-chip";
      const swatch = document.createElement("i");
      swatch.style.background = PALETTE[index % PALETTE.length];
      chip.appendChild(swatch);
      chip.appendChild(document.createTextNode(s.label || s.name));
      legend.appendChild(chip);
    });
    head.appendChild(legend);
    wrap.appendChild(head);
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 160;
    canvas.className = "telemetry-canvas";
    wrap.appendChild(canvas);
    drawChart(canvas, seriesList, options);
    return wrap;
  }

  // Render all chart groups into the container. Empty container when there is
  // nothing to show; callers hide the section then.
  function renderInto(container, payload) {
    if (!container) return false;
    container.replaceChildren();
    const groups = groupSeries(payload);
    let any = false;
    if (groups.os.length) {
      container.appendChild(chartBlock("OS vitals", "%", groups.os, { fixedMin: 0, fixedMax: 100 }));
      any = true;
    }
    if (groups.temps.length) {
      container.appendChild(chartBlock("Temperatures", "°C", groups.temps, { fixedMin: 0 }));
      any = true;
    }
    if (groups.fans.length) {
      container.appendChild(chartBlock("Fans", "RPM", groups.fans, { fixedMin: 0 }));
      any = true;
    }
    if (!any) {
      const note = document.createElement("p");
      note.className = "telemetry-empty";
      note.textContent = "No history yet — samples appear as the hub polls this server.";
      container.appendChild(note);
    }
    return any;
  }

  root.kvmTelemetryGraphs = { groupSeries, renderInto, drawChart };
})(typeof window !== "undefined" ? window : globalThis);
