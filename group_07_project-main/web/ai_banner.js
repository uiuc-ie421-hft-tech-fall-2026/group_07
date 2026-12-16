// "Turn on AI features" banner (index.html, servers.html, hub.html).
//
// Once per browser session after each sign-in (login.html clears the flag), if no model provider is
// usable, a dismissible banner says how to turn AI features on. It never blocks the page. It reads
// kvm-hub's /hub/api/ai-status, which reports only whether AI is usable and the viewer's role, never
// key material. Admins get a link to the Hub page's API keys; other roles are told to ask an admin.
(function (root) {
  "use strict";

  const KEY = "kvm-ai-banner";
  const TEXT = "To turn on AI features (hardware lookups, screen reading, the hub agent), add an API key or a " +
    "local model endpoint.";

  // What the banner shows for an /hub/api/ai-status answer, or null for no banner (exported for tests).
  function bannerFor(status) {
    if (!status || status.usable !== false) return null;
    return status.can_configure ? { text: TEXT, link: { href: "/hub.html#agent-keys", label: "Add a key on the Hub page" } }
      : { text: TEXT + " Ask an admin to set one up.", link: null };
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { bannerFor, KEY, TEXT };
  if (typeof document === "undefined" || !document.addEventListener) return;

  function seen() {
    try {
      return root.sessionStorage.getItem(KEY) === "shown";
    } catch {
      return false;
    }
  }

  function remember() {
    try {
      root.sessionStorage.setItem(KEY, "shown");
    } catch { /* storage off: it shows on each page */ }
  }

  async function check() {
    if (seen()) return;
    let status;
    try {
      const response = await fetch("/hub/api/ai-status", { credentials: "same-origin" });
      if (!response.ok) return;   // signed out, or no kvm-hub: say nothing
      status = await response.json();
    } catch {
      return;
    }
    const banner = bannerFor(status);
    if (!banner) return;
    remember();
    const box = document.createElement("div");
    box.className = "ai-banner";
    box.setAttribute("role", "status");
    const text = document.createElement("span");
    text.textContent = banner.text + " ";
    box.appendChild(text);
    if (banner.link) {
      const link = document.createElement("a");
      link.href = banner.link.href;
      link.textContent = banner.link.label;
      box.appendChild(link);
    }
    const close = document.createElement("button");
    close.type = "button";
    close.className = "ai-banner-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "×";
    close.addEventListener("click", () => box.remove());
    box.appendChild(close);
    const header = document.querySelector("header.topbar");
    if (header && header.parentNode) header.parentNode.insertBefore(box, header.nextSibling);
    else document.body.insertBefore(box, document.body.firstChild);
  }

  document.addEventListener("DOMContentLoaded", check);
})(typeof window !== "undefined" ? window : globalThis);
