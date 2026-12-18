// While the BMC console (the #bmc-video frame, bmc-console.html) is open and this tab is visible,
// share the frame it decodes with the hub every few seconds. An X9 BMC serves one iKVM session, so
// while this console holds it the BMC's own preview is blank; console_screenshot (agents, the
// Servers page) then uses the frame shared here.
(function () {
  const INTERVAL_MS = 4000;
  const ENDPOINT = "/hub/api/console/frame";

  // The console page (bmc-console.html) marks its canvas once a full frame is decoded and
  // drops the mark when the display sleeps, the session drops or another viewer takes over.
  // What stays painted then is the last pre-invalidation image: sharing it would keep the
  // hub's frame looking fresh indefinitely, so only a marked canvas is shared at all.
  function consoleCanvas(doc) {
    const frame = doc.getElementById("bmc-video");
    if (!frame || frame.hidden) return null;
    try {
      const canvas = frame.contentDocument && frame.contentDocument.querySelector("#screen canvas");
      return canvas && canvas.width >= 64 && canvas.height >= 64 && canvas.kvmCompleteFrame ? canvas : null;
    } catch {
      return null;
    }
  }

  function shouldShare(doc) {
    return !doc.hidden && consoleCanvas(doc) !== null;
  }

  // Which server the frame shows and which load of the console page drew it. app.js sets
  // data-server when it loads the page ("" for kvm-bmc-video's default, which the hub takes as
  // its one X9). A frame is sent only if neither changed while it was being encoded.
  function frameSource(doc) {
    const frame = doc.getElementById("bmc-video");
    if (!frame) return null;
    return { server: frame.getAttribute("data-server") || "", src: String(frame.src || "") };
  }

  function frameEndpoint(server) {
    return server ? `${ENDPOINT}?server=${encodeURIComponent(server)}` : ENDPOINT;
  }

  let sending = false;
  let refused = false; // a viewer may watch the console but not supply the screen agents see
  async function share() {
    if (refused || sending || !shouldShare(document)) return;
    const canvas = consoleCanvas(document);
    const source = frameSource(document);
    sending = true;
    try {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
      const now = frameSource(document);
      // Another server or a reload while encoding: this frame may not be the named server's.
      // And a sleep, drop or takeover in that time invalidates this very canvas: the encoded
      // image is then a pre-invalidation frame, which must not be uploaded as a fresh one.
      if (blob && canvas.kvmCompleteFrame && now && now.server === source.server && now.src === source.src && shouldShare(document)) {
        const response = await fetch(frameEndpoint(source.server), {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "image/jpeg" },
          body: blob
        });
        if (response.status === 403) refused = true;
      }
    } catch {
      // The next tick tries again; a missing frame only makes the screenshot fall back.
    } finally {
      sending = false;
    }
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { consoleCanvas, shouldShare, frameSource, frameEndpoint, share };
  } else {
    setInterval(share, INTERVAL_MS);
  }
})();
