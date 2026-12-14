// While the BMC console (the #bmc-video frame, bmc-console.html) is open and this tab is visible,
// share the frame it decodes with the hub every few seconds. An X9 BMC serves one iKVM session, so
// while this console holds it the BMC's own preview is blank; console_screenshot (agents, the
// Servers page) then uses the frame shared here.
(function () {
  const INTERVAL_MS = 4000;
  const ENDPOINT = "/hub/api/console/frame";

  function consoleCanvas(doc) {
    const frame = doc.getElementById("bmc-video");
    if (!frame || frame.hidden) return null;
    try {
      const canvas = frame.contentDocument && frame.contentDocument.querySelector("#screen canvas");
      return canvas && canvas.width >= 64 && canvas.height >= 64 ? canvas : null;
    } catch {
      return null;
    }
  }

  function shouldShare(doc) {
    return !doc.hidden && consoleCanvas(doc) !== null;
  }

  let sending = false;
  let refused = false; // a viewer may watch the console but not supply the screen agents see
  async function share() {
    if (refused || sending || !shouldShare(document)) return;
    const canvas = consoleCanvas(document);
    sending = true;
    try {
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.8));
      if (blob) {
        const response = await fetch(ENDPOINT, {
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
    module.exports = { consoleCanvas, shouldShare };
  } else {
    setInterval(share, INTERVAL_MS);
  }
})();
