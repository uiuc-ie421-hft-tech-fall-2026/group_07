// Thermal camera tab (docs/THERMAL-CAMERA.md): the false-colour preview polled through kvm-web,
// its temperature scale, the named regions drawn over it with their temperatures, and a Snapshot
// button for operators. The tab stays hidden unless the hub's kvm-thermal-camera service is on.
(function (root) {
  "use strict";

  // Pure view logic, shared with tests/thermal_camera_ui.test.cjs.
  const view = {
    formatC(value) {
      return typeof value === "number" && Number.isFinite(value) ? value.toFixed(1) + " °C" : "–";
    },
    tone(state) {
      return state === "critical" ? "fault" : state === "warning" ? "warn" : "ok";
    },
    percent(fraction) {
      const value = Math.max(0, Math.min(1, Number(fraction) || 0));
      return (value * 100).toFixed(2) + "%";
    },
    // An overlay box in percentages of the preview, so it scales with the image.
    boxStyle(region) {
      return { left: view.percent(region.x), top: view.percent(region.y),
        width: view.percent(region.w), height: view.percent(region.h) };
    },
    regionLabel(region) {
      return region.name + " " + view.formatC(region.max_c);
    },
    regionDetail(region) {
      const limits = [];
      if (typeof region.warn_c === "number") limits.push("warning at " + view.formatC(region.warn_c));
      if (typeof region.crit_c === "number") limits.push("critical at " + view.formatC(region.crit_c));
      return "max " + view.formatC(region.max_c) + ", mean " + view.formatC(region.mean_c) + ", min " +
        view.formatC(region.min_c) + (limits.length ? " (" + limits.join(", ") + ")" : "");
    },
    summary(reading) {
      if (!reading) return "No frame from the camera yet.";
      if (reading.stale) return "The camera has not sent a fresh frame" + (reading.error ? ": " + reading.error : ".");
      const hottest = reading.hottest || {};
      const where = typeof hottest.fx === "number" ?
        " at " + Math.round(hottest.fx * 100) + "% across, " + Math.round(hottest.fy * 100) + "% down" : "";
      const alerts = reading.alerts || [];
      const over = alerts.length ? alerts.length + " region" + (alerts.length === 1 ? "" : "s") + " over threshold: " +
        alerts.map((item) => item.region).join(", ") + "." :
        (reading.regions || []).length ? "Every region is within its thresholds." : "No regions are set up.";
      return "Hottest " + view.formatC(reading.max_c) + where + ". " + over;
    },
    // Poll at the camera's rate, but never more than once a second.
    pollDelay(status) {
      const fps = status && typeof status.fps === "number" && status.fps > 0 ? status.fps : 1;
      return Math.max(1000, Math.round(1000 / fps));
    },
    canSnapshot(role) {
      return role === "operator" || role === "admin";
    },
    snapshotError(status, error) {
      if (status === 403) return "An operator or admin can save snapshots.";
      if (status === 429 || status === 409) return "A snapshot was just saved; try again in a second.";
      if (status === 503) return "No fresh frame to save" + (error ? " (" + error + ")" : "") + ".";
      return "Snapshot failed: " + (error || "HTTP " + status);
    },
    snapshotLine(item) {
      const alerts = item.alerts && item.alerts.length ? " · over threshold: " + item.alerts.join(", ") : "";
      return (item.saved_at || item.id) + " · max " + view.formatC(item.max_c) + alerts;
    },
  };
  root.ThermalCameraView = view;
  if (typeof module !== "undefined" && module.exports) module.exports = view;
  if (!root.document) return;

  const document = root.document;
  const $ = (id) => document.getElementById(id);
  const TAB = "thermal-camera";
  let status = null;
  let role = null;
  let active = false;
  let timer = null;
  let busy = false;
  let refreshGeneration = 0;
  let snapshotsGeneration = 0;

  async function getJson(path, options) {
    const response = await root.fetch(path, Object.assign({ credentials: "same-origin" }, options || {}));
    const data = await response.json().catch(() => ({}));
    return { ok: response.ok, status: response.status, data };
  }

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function render(reading) {
    $("thermal-camera-summary").textContent = view.summary(reading);
    $("thermal-camera-meta").textContent = !reading ? "Waiting for a frame" :
      reading.stale ? "Stale" : "Updated " + (reading.observed_at || "").replace("T", " ").replace("Z", " UTC");
    if (!reading) {
      // Blank measurements are safer than leaving the last frame's precise-looking
      // scale and overlays on screen after the reading behind them is gone.
      $("thermal-camera-scale-min").textContent = view.formatC(null);
      $("thermal-camera-scale-max").textContent = view.formatC(null);
      $("thermal-camera-boxes").replaceChildren();
      const marker = $("thermal-camera-hottest");
      marker.hidden = true;
      marker.title = "";
      $("thermal-camera-regions").replaceChildren();
      return;
    }
    const scale = reading.scale || { min_c: reading.min_c, max_c: reading.max_c };
    $("thermal-camera-scale-min").textContent = view.formatC(scale.min_c);
    $("thermal-camera-scale-max").textContent = view.formatC(scale.max_c);
    const boxes = (reading.regions || []).map((region) => {
      const box = el("div", "thermal-camera-box");
      box.dataset.tone = view.tone(region.state);
      Object.assign(box.style, view.boxStyle(region));
      box.append(el("span", "", view.regionLabel(region)));
      return box;
    });
    $("thermal-camera-boxes").replaceChildren(...boxes);
    const hottest = reading.hottest || {};
    const marker = $("thermal-camera-hottest");
    marker.hidden = typeof hottest.fx !== "number";
    Object.assign(marker.style, { left: view.percent(hottest.fx), top: view.percent(hottest.fy) });
    marker.title = "Hottest point " + view.formatC(hottest.c);
    const items = (reading.regions || []).map((region) => {
      const item = el("li");
      item.dataset.tone = view.tone(region.state);
      item.append(el("span", "record-title", region.name), el("span", "status-badge", region.state),
        el("span", "note", view.regionDetail(region)));
      return item;
    });
    $("thermal-camera-regions").replaceChildren(...items);
  }

  async function refresh() {
    if (!status || !active) return;
    // Only the newest poll may render, and never after the operator leaves the tab:
    // a slow reply must not reopen the image or overwrite a fresher reading.
    const generation = ++refreshGeneration;
    try {
      const result = await getJson("/api/thermal-camera/reading");
      if (!active || generation !== refreshGeneration) return;
      render(result.ok ? result.data : null);
      if (result.ok) $("thermal-camera-image").src = "/api/thermal-camera/frame.png?t=" + Date.now();
    } catch (error) {
      if (!active || generation !== refreshGeneration) return;
      render(null);
      $("thermal-camera-summary").textContent = "Thermal camera unavailable: " + error.message;
    }
  }

  async function loadSnapshots() {
    // Snapshot saves start a newer list load; an older slow reply must not erase it.
    const generation = ++snapshotsGeneration;
    const result = await getJson("/api/thermal-camera/snapshots").catch(() => null);
    if (generation !== snapshotsGeneration) return;
    const list = $("thermal-camera-snapshots");
    if (!result || !result.ok) return;
    list.replaceChildren(...(result.data.snapshots || []).slice(0, 10).map((item) => {
      const entry = el("li");
      const link = el("a", "", view.snapshotLine(item));
      link.href = "/api/thermal-camera/snapshots/" + encodeURIComponent(item.id) + ".png";
      link.target = "_blank";
      link.rel = "noopener";
      entry.append(link);
      return entry;
    }));
  }

  async function snapshot() {
    if (busy || !view.canSnapshot(role)) return;
    busy = true;
    $("thermal-camera-snapshot").disabled = true;
    $("thermal-camera-snapshot-status").textContent = "Saving snapshot…";
    try {
      const result = await getJson("/api/thermal-camera/snapshot", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: "{}" });
      $("thermal-camera-snapshot-status").textContent = result.ok ?
        "Saved snapshot " + result.data.id + " (hottest " + view.formatC(result.data.max_c) + "); it is in the Activity log." :
        view.snapshotError(result.status, result.data.error);
      if (result.ok) await loadSnapshots();
    } catch (error) {
      $("thermal-camera-snapshot-status").textContent = view.snapshotError(0, error.message);
    } finally {
      busy = false;
      $("thermal-camera-snapshot").disabled = !view.canSnapshot(role);
    }
  }

  function schedule() {
    root.clearTimeout(timer);
    if (!active) return;
    timer = root.setTimeout(async () => {
      if (!document.hidden) await refresh();
      schedule();
    }, view.pollDelay(status));
  }

  document.addEventListener("DOMContentLoaded", async () => {
    if (!$("thermal-camera-image")) return;
    const tab = document.querySelector('[data-tab-button="' + TAB + '"]');
    let result = null;
    try {
      result = await getJson("/api/thermal-camera/status");
    } catch (error) {
      result = null;
    }
    if (!result || !result.ok || !result.data.configured) return;   // the tab stays hidden
    status = result.data;
    if (tab) tab.hidden = false;
    if (status.width && status.height) $("thermal-camera-stage").style.aspectRatio = status.width + " / " + status.height;
    $("thermal-camera-note").hidden = status.verified !== false;
    $("thermal-camera-source").textContent = (status.source === "fake" ? "Simulated camera" : "Camera: " + status.source) +
      (status.server ? " watching " + status.server : "");
    try {
      role = ((await getJson("/api/auth/me")).data || {}).role || null;
    } catch (error) {
      role = null;
    }
    $("thermal-camera-snapshot").disabled = !view.canSnapshot(role);
    $("thermal-camera-snapshot-status").textContent = view.canSnapshot(role) ?
      "A snapshot saves the picture and its readings on the hub and records it in the Activity log." :
      "An operator or admin can save snapshots.";
    $("thermal-camera-snapshot").addEventListener("click", snapshot);
    document.addEventListener("console:tab", (event) => {
      active = event.detail === TAB;
      if (active) {
        refresh();
        loadSnapshots();
      }
      schedule();
    });
  });
})(typeof window !== "undefined" ? window : globalThis);
