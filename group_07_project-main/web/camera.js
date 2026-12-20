// Always-live authenticated webcam viewer backed by /whep/webcam/whep.
// Deliberately avoids native <video controls> so no timeline or timestamp appears.
(function (root) {
  "use strict";

  const WHEP_URL = "/whep/webcam/whep";
  const ICE_WAIT_MS = 1500;
  const RETRY_DELAYS_MS = [1000, 2000, 4000, 5000];

  function waitForIceGathering(pc, timeoutMs) {
    if (!pc || pc.iceGatheringState === "complete") return Promise.resolve();
    return new Promise((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (typeof pc.removeEventListener === "function") {
          pc.removeEventListener("icegatheringstatechange", onChange);
        }
        resolve();
      };
      const onChange = () => {
        if (pc.iceGatheringState === "complete") done();
      };
      const timer = setTimeout(done, timeoutMs);
      if (typeof pc.addEventListener === "function") {
        pc.addEventListener("icegatheringstatechange", onChange);
      } else {
        done();
      }
    });
  }

  function resolveSessionUrl(locationHeader) {
    if (!locationHeader || typeof locationHeader !== "string") return null;
    try {
      const base = root.location && root.location.href ? root.location.href : "https://localhost/camera.html";
      const baseUrl = new URL(base);
      const url = new URL(locationHeader, baseUrl);
      return url.origin === baseUrl.origin && url.pathname.startsWith("/whep/webcam/") ? url.toString() : null;
    } catch {
      return null;
    }
  }

  function startCameraViewer() {
    const doc = root.document;
    if (!doc) return null;
    const video = doc.getElementById("camera-video");
    const stage = doc.getElementById("camera-stage");
    const badge = doc.getElementById("camera-badge");
    const status = doc.getElementById("camera-status");
    const pauseBtn = doc.getElementById("camera-pause");
    const muteBtn = doc.getElementById("camera-mute");
    const fullscreenBtn = doc.getElementById("camera-fullscreen");
    if (!video || !badge || !status || !pauseBtn || !muteBtn || !fullscreenBtn) return null;

    let pc = null;
    let sessionUrl = null;
    let generation = 0;
    let retryTimer = null;
    let retryCount = 0;
    let paused = false;
    let closed = false;
    let stream = null;

    video.muted = true;

    function setBadge(label, tone, note) {
      badge.textContent = label;
      badge.dataset.tone = tone;
      if (note) {
        status.textContent = note;
        status.hidden = false;
      } else {
        status.textContent = "";
        status.hidden = true;
      }
    }

    function syncButtons() {
      pauseBtn.textContent = paused ? "Resume" : "Pause";
      pauseBtn.setAttribute("aria-pressed", String(paused));
      muteBtn.textContent = video.muted ? "Unmute" : "Mute";
      muteBtn.setAttribute("aria-pressed", String(video.muted));
    }

    function clearRetry() {
      if (retryTimer !== null) {
        clearTimeout(retryTimer);
        retryTimer = null;
      }
    }

    function deleteSession(url) {
      if (!url || typeof root.fetch !== "function") return;
      try {
        const result = root.fetch(url, { method: "DELETE", credentials: "same-origin", keepalive: true });
        if (result && typeof result.catch === "function") result.catch(() => {});
      } catch {
        // Best-effort teardown on unload or reconnect.
      }
    }

    function teardownPeer() {
      clearRetry();
      if (sessionUrl) {
        deleteSession(sessionUrl);
        sessionUrl = null;
      }
      if (pc) {
        pc.onconnectionstatechange = null;
        pc.ontrack = null;
        try { pc.close(); } catch { /* already closed */ }
        pc = null;
      }
      stream = null;
    }

    function scheduleRetry(reason) {
      if (closed || paused) return;
      clearRetry();
      const delay = RETRY_DELAYS_MS[Math.min(retryCount, RETRY_DELAYS_MS.length - 1)];
      retryCount += 1;
      setBadge("Reconnecting…", "error", reason || "Stream interrupted. Reconnecting…");
      retryTimer = setTimeout(() => {
        retryTimer = null;
        connect();
      }, delay);
    }

    async function connect() {
      if (closed || paused) return;
      generation += 1;
      const run = generation;
      teardownPeer();
      video.srcObject = null;
      setBadge("Connecting…", "connecting", "Connecting to live camera…");

      const Peer = root.RTCPeerConnection;
      if (typeof Peer !== "function" || typeof root.fetch !== "function") {
        setBadge("Unavailable", "error", "This browser does not support WebRTC live playback.");
        return;
      }

      const peer = new Peer();
      pc = peer;
      const localStream = typeof root.MediaStream === "function" ? new root.MediaStream() : null;
      stream = localStream;

      peer.ontrack = (event) => {
        if (run !== generation || paused) return;
        if (event.streams && event.streams[0]) {
          video.srcObject = event.streams[0];
        } else if (stream && event.track && typeof stream.addTrack === "function") {
          stream.addTrack(event.track);
          video.srcObject = stream;
        }
        const playResult = typeof video.play === "function" ? video.play() : null;
        if (playResult && typeof playResult.catch === "function") playResult.catch(() => {});
      };

      peer.onconnectionstatechange = () => {
        if (run !== generation || closed) return;
        const state = peer.connectionState;
        if (state === "connected") {
          retryCount = 0;
          if (!paused) setBadge("Live", "live", "");
        } else if (state === "disconnected" || state === "failed") {
          scheduleRetry("Stream interrupted. Reconnecting…");
        }
      };

      try {
        peer.addTransceiver("video", { direction: "recvonly" });
        peer.addTransceiver("audio", { direction: "recvonly" });
        const offer = await peer.createOffer();
        if (run !== generation || closed || paused) return;
        await peer.setLocalDescription(offer);
        await waitForIceGathering(peer, ICE_WAIT_MS);
        if (run !== generation || closed || paused) return;

        const sdp = (peer.localDescription && peer.localDescription.sdp) || offer.sdp;
        const response = await root.fetch(WHEP_URL, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/sdp" },
          body: sdp,
        });
        if (run !== generation || closed || paused) {
          if (response && response.headers && typeof response.headers.get === "function") {
            deleteSession(resolveSessionUrl(response.headers.get("Location")));
          }
          return;
        }
        if (!response.ok) {
          throw new Error(response.status === 404 ? "Camera stream is not running." : `Camera error (HTTP ${response.status}).`);
        }
        sessionUrl = response.headers && typeof response.headers.get === "function"
          ? resolveSessionUrl(response.headers.get("Location")) : null;
        const answer = await response.text();
        if (run !== generation || closed || paused) return;
        await peer.setRemoteDescription({ type: "answer", sdp: answer });
      } catch (error) {
        if (run !== generation || closed || paused) return;
        teardownPeer();
        scheduleRetry((error && error.message) || "Unable to connect to camera.");
      }
    }

    function togglePause() {
      paused = !paused;
      syncButtons();
      if (paused) {
        clearRetry();
        if (typeof video.pause === "function") video.pause();
        setBadge("Paused", "paused", "Paused · click Resume for live");
        return;
      }
      if (!pc || pc.connectionState !== "connected") {
        retryCount = 0;
        connect();
        return;
      }
      setBadge("Live", "live", "");
      const result = typeof video.play === "function" ? video.play() : null;
      if (result && typeof result.catch === "function") result.catch(() => {});
    }

    function toggleMute() {
      video.muted = !video.muted;
      syncButtons();
    }

    function toggleFullscreen() {
      const target = stage || video;
      if (doc.fullscreenElement && typeof doc.exitFullscreen === "function") {
        doc.exitFullscreen();
      } else if (target && typeof target.requestFullscreen === "function") {
        const result = target.requestFullscreen();
        if (result && typeof result.catch === "function") result.catch(() => {});
      }
    }

    pauseBtn.addEventListener("click", togglePause);
    video.addEventListener("click", togglePause);
    muteBtn.addEventListener("click", toggleMute);
    fullscreenBtn.addEventListener("click", toggleFullscreen);

    doc.addEventListener("keydown", (event) => {
      if (event.code !== "Space" && event.key !== " ") return;
      const tag = event.target && event.target.tagName ? event.target.tagName.toUpperCase() : "";
      if (tag === "BUTTON" || tag === "A" || tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (typeof event.preventDefault === "function") event.preventDefault();
      togglePause();
    });

    function shutdown() {
      closed = true;
      generation += 1;
      teardownPeer();
      video.srcObject = null;
    }

    if (typeof root.addEventListener === "function") {
      root.addEventListener("pagehide", shutdown);
      root.addEventListener("beforeunload", shutdown);
    }

    syncButtons();
    connect();
    return { connect, togglePause, toggleMute, shutdown };
  }

  root.kvmCamera = { startCameraViewer, resolveSessionUrl };
  if (root.document && typeof root.document.addEventListener === "function") {
    root.document.addEventListener("DOMContentLoaded", startCameraViewer);
  }
})(typeof window !== "undefined" ? window : globalThis);
