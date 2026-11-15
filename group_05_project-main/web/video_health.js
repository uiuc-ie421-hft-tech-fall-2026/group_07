document.addEventListener("DOMContentLoaded", () => {
  const status = document.getElementById("video-health-status");
  if (!status) return;

  async function refreshVideoHealth() {
    try {
      const response = await fetch("/api/video/health", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      const age = typeof data.last_frame_age_s === "number" && Number.isFinite(data.last_frame_age_s)
        ? `${data.last_frame_age_s.toFixed(1)}s ago` : "no frame observed";
      status.textContent = data.ok ? `Video frames active · ${age}` : `Video frames stale · ${age}`;
      status.dataset.health = data.ok ? "active" : "stale";
    } catch (error) {
      status.textContent = `Video health unavailable · ${error.message}`;
      status.dataset.health = "unknown";
    }
  }

  refreshVideoHealth();
  setInterval(() => {
    if (!document.hidden) refreshVideoHealth();
  }, 3000);
});
