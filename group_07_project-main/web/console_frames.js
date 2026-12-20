// While the BMC console (the #bmc-video frame, bmc-console.html) is open and this tab is visible,
// share the frame it decodes with the hub every few seconds, as soon as it first draws, and once
// more as it closes. An X9 BMC serves one iKVM session, so while this console holds it the BMC's
// own preview is blank; console_screenshot (agents, the Servers page) and the dashboard's snapshots
// then use the frame shared here.
(function () {
  const INTERVAL_MS = 4000;
  const FIRST_MS = 500;  // after the console first draws, so the frame is on screen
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

  // A copy of the console's picture drawn into this page now, since the console page itself is
  // about to go.
  function copyCanvas(doc, canvas) {
    if (!canvas) return null;
    const copy = doc.createElement("canvas");
    copy.width = canvas.width;
    copy.height = canvas.height;
    const context = copy.getContext && copy.getContext("2d");
    if (!context) return null;
    context.drawImage(canvas, 0, 0);
    // The copy stands for what the console showed when captured; the upload check reads it here.
    copy.kvmCompleteFrame = canvas.kvmCompleteFrame;
    return copy;
  }

  const published = new WeakMap();
  let sending = false;
  let refused = false; // a viewer may watch the console but not supply the screen agents see
  // last: app.js is closing the console (the "bmc:closing" event), so send a copy of what it
  // shows now whatever happens to the page while it is encoded.
  async function share(last = false) {
    if (refused || (sending && !last) || !shouldShare(document)) return;
    const source = frameSource(document);
    const original = consoleCanvas(document);
    if (!original || !source) return;
    const decoded = original.kvmDecoded;
    const epoch = original.kvmEpoch;
    // A timer tick alone cannot renew a frozen picture.
    if (decoded !== undefined && published.get(original) === decoded) return;
    const canvas = last ? copyCanvas(document, original) : original;
    if (!canvas) return;
    if (!last) sending = true;
    try {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
      const now = frameSource(document);
      // Another server or a reload while encoding: this frame may not be the named server's.
      // And a sleep, drop or takeover in that time invalidates this very canvas: the encoded
      // image is then a pre-invalidation frame, which must not be uploaded as a fresh one.
      // The same canvas can already be marked again after waking. Closing may
      // detach it, but must never overwrite a newer decode or a new session.
      if (!blob || !canvas.kvmCompleteFrame || original.kvmEpoch !== epoch) return;
      if (decoded !== undefined && published.get(original) >= decoded) return;
      if (last ? (now && now.src && now.src !== "about:blank" && now.src !== source.src) :
          (!now || now.server !== source.server || now.src !== source.src ||
           document.hidden || consoleCanvas(document) !== original)) return;
      if (decoded !== undefined) published.set(original, decoded);
      const response = await fetch(frameEndpoint(source.server), {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "image/jpeg" },
        body: blob
      });
      if (response.status === 403) refused = true;
      // The dashboard lists again, if it is on screen, to show this frame.
      else if (response.ok && typeof CustomEvent === "function") {
        document.dispatchEvent(new CustomEvent("console:frame-shared", { detail: { server: source.server } }));
      }
    } catch {
      // The next tick tries again; a missing frame only makes the screenshot fall back.
    } finally {
      if (!last) sending = false;
    }
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { consoleCanvas, shouldShare, frameSource, frameEndpoint, share };
  } else {
    setInterval(share, INTERVAL_MS);
    document.addEventListener("bmc:source", () => { if (window.__bmcVideoSource) setTimeout(share, FIRST_MS); });
    document.addEventListener("bmc:closing", () => share(true));
  }
})();
