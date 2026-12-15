// A WHEP-capable player can use a short-lived URL when it cannot send the console cookie.
(function (root) {
  "use strict";

  async function copyVideoLink(fetcher, clipboard, origin) {
    const response = await fetcher("/api/video/token", { credentials: "same-origin", cache: "no-store" });
    if (!response.ok) throw new Error("Sign in to get a player link");
    const data = await response.json();
    const url = new URL(data.url, origin);
    if (url.origin !== origin || !url.pathname.startsWith("/whep/") || !url.searchParams.get("token")) {
      throw new Error("The server returned an invalid player link");
    }
    await clipboard.writeText(url.href);
    return data.expires_in;
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { copyVideoLink };
  if (!root.document) return;
  root.document.addEventListener("DOMContentLoaded", () => {
    const button = root.document.getElementById("video-link-copy");
    const status = root.document.getElementById("video-link-status");
    if (!button || !status) return;
    button.addEventListener("click", async () => {
      button.disabled = true;
      status.textContent = "Getting link…";
      try {
        const seconds = await copyVideoLink(root.fetch.bind(root), root.navigator.clipboard, root.location.origin);
        status.textContent = `Copied WHEP link. Start playback within ${seconds} seconds.`;
      } catch (error) {
        status.textContent = error.message || "Could not copy the player link";
      } finally {
        button.disabled = false;
      }
    });
  });
})(typeof window !== "undefined" ? window : globalThis);
