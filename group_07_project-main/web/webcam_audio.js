(function () {
  "use strict";

  const SECONDS = 300;
  const BANDS = 64;
  const FLOOR = -90;
  const palette = [
    [23, 33, 59], [38, 61, 121], [134, 59, 139], [224, 113, 63], [255, 240, 167]
  ];

  function spectrumColor(db) {
    const position = Math.max(0, Math.min(palette.length - 1, (db - FLOOR) / -FLOOR * (palette.length - 1)));
    const index = Math.min(Math.floor(position), palette.length - 2);
    const mix = position - index;
    const rgb = palette[index].map((channel, i) => Math.round(channel + mix * (palette[index + 1][i] - channel)));
    return `rgb(${rgb.join(",")})`;
  }

  function visibleSamples(data, now) {
    if (!data || data.band_hz !== 125 || !Array.isArray(data.samples)) return [];
    return data.samples.slice(-SECONDS).filter(sample => Array.isArray(sample) && sample.length === 4 &&
      sample.slice(0, 3).every(Number.isFinite) && sample[0] >= now - SECONDS && sample[0] <= now + 1 &&
      Array.isArray(sample[3]) && sample[3].length === BANDS && sample[3].every(Number.isFinite));
  }

  function chartFrame(canvas, now, tickLabels) {
    const ctx = canvas.getContext("2d");
    const x0 = 58, x1 = canvas.width - 16, y0 = 12, y1 = canvas.height - 27;
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#101927";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.font = "12px sans-serif";
    ctx.strokeStyle = "#293649";
    ctx.fillStyle = "#b3c3d4";
    ctx.textBaseline = "middle";
    for (const [position, label] of tickLabels) {
      const y = y0 + position * (y1 - y0);
      ctx.beginPath(); ctx.moveTo(x0, y); ctx.lineTo(x1, y); ctx.stroke();
      ctx.textAlign = "right"; ctx.fillText(label, x0 - 7, y);
    }
    ctx.textAlign = "center";
    for (let minutes = 5; minutes >= 0; minutes--) {
      const x = x1 - minutes * (x1 - x0) / 5;
      ctx.beginPath(); ctx.moveTo(x, y0); ctx.lineTo(x, y1); ctx.stroke();
      ctx.fillText(minutes ? `−${minutes}m` : "now", x, y1 + 15);
    }
    return { ctx, x0, x1, y0, y1, x: timestamp => x1 - (now - timestamp) * (x1 - x0) / SECONDS };
  }

  function volume(canvas, samples, now) {
    const { ctx, x0, x1, y0, y1, x } = chartFrame(canvas, now,
      [[0, "0 dBFS"], [1 / 3, "−30"], [2 / 3, "−60"], [1, "−90"]]);
    const y = value => y0 + Math.max(0, Math.min(1, value / FLOOR)) * (y1 - y0);
    ctx.save();
    ctx.beginPath(); ctx.rect(x0, y0, x1 - x0, y1 - y0); ctx.clip();
    for (const [field, color] of [[2, "#f5b76b"], [1, "#63dfce"]]) {
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.7;
      ctx.beginPath();
      let previous = null;
      for (const sample of samples) {
        if (previous === null || sample[0] - previous > 2.5) ctx.moveTo(x(sample[0]), y(sample[field]));
        else ctx.lineTo(x(sample[0]), y(sample[field]));
        previous = sample[0];
      }
      ctx.stroke();
      const latest = samples.at(-1);
      if (latest) {
        ctx.fillStyle = color;
        ctx.beginPath(); ctx.arc(x(latest[0]), y(latest[field]), 2.5, 0, Math.PI * 2); ctx.fill();
      }
    }
    ctx.restore();
  }

  function spectrogram(canvas, samples, now) {
    const { ctx, x0, x1, y0, y1, x } = chartFrame(canvas, now,
      [[0, "8 kHz"], [0.25, "6 kHz"], [0.5, "4 kHz"], [0.75, "2 kHz"], [1, "0 Hz"]]);
    const cellWidth = (x1 - x0) / SECONDS;
    const cellHeight = (y1 - y0) / BANDS;
    ctx.save();
    ctx.beginPath(); ctx.rect(x0, y0, x1 - x0, y1 - y0); ctx.clip();
    for (const sample of samples) {
      const left = x(sample[0]) - cellWidth;
      for (let i = 0; i < BANDS; i++) {
        ctx.fillStyle = spectrumColor(sample[3][i]);
        ctx.fillRect(left, y1 - (i + 1) * cellHeight, cellWidth + 0.5, cellHeight + 0.5);
      }
    }
    ctx.restore();
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { spectrumColor, visibleSamples };
  }
  if (typeof document === "undefined") return;

  const status = document.getElementById("webcam-audio-status");
  const level = document.getElementById("webcam-audio-level");
  const volumeChart = document.getElementById("webcam-volume-chart");
  const spectrumChart = document.getElementById("webcam-spectrogram");
  let inFlight = false;
  let lastData = null;

  async function refresh() {
    if (document.hidden || inFlight) return;
    inFlight = true;
    let now = Date.now() / 1000;
    let message = "Microphone history unavailable";
    let live = false;
    try {
      const response = await fetch("/webcam_audio.json", { cache: "no-store", credentials: "same-origin" });
      const serverTime = Date.parse(response.headers.get("Date")) / 1000;
      if (Number.isFinite(serverTime)) now = serverTime;
      if (response.ok) {
        const data = await response.json();
        if (data && data.band_hz === 125 && Number.isFinite(data.updated_at)) {
          lastData = data;
          live = data.status === "live" && Math.abs(now - data.updated_at) <= 5;
          message = live ? "Live" : Math.abs(now - data.updated_at) > 5 ? "Microphone history is stale" : "Waiting for microphone";
        }
      } else if (response.status === 401 || response.status === 403) {
        lastData = null;
        message = "Sign in to view microphone history";
      }
    } catch (_) { /* Network errors leave the previous history visibly unavailable. */ }
    try {
      const samples = visibleSamples(lastData, now);
      status.textContent = message;
      level.textContent = live && samples.length ? `${samples.at(-1)[1].toFixed(1)} dBFS RMS` : "— dBFS";
      volume(volumeChart, samples, now);
      spectrogram(spectrumChart, samples, now);
    } finally {
      inFlight = false;
    }
  }

  refresh();
  setInterval(refresh, 2000);
  document.addEventListener("visibilitychange", refresh);
})();
