// Video frame health rides on the agent observation that console_status.js
// already polls, so this view makes no requests of its own.
function videoHealthText(observation) {
  const health = observation?.video_health;
  if (!health || typeof health !== "object") return { text: "Video health unavailable", health: "unknown" };
  const age = typeof health.last_frame_age_s === "number" && Number.isFinite(health.last_frame_age_s)
    ? `${health.last_frame_age_s.toFixed(1)}s ago` : "no frame observed";
  return health.ok === true
    ? { text: `Video frames active · ${age}`, health: "active" }
    : { text: `Video frames stale · ${age}`, health: "stale" };
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => {
  const status = document.getElementById("video-health-status");
  if (!status) return;
  document.addEventListener("console:status", (event) => {
    const view = videoHealthText(event.detail?.observation);
    if (status.textContent !== view.text) status.textContent = view.text;
    status.dataset.health = view.health;
  });
});
