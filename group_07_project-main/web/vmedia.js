// BMC virtual media on the Servers page: which image a server's virtual CD holds, and for operators
// a form to insert an ISO from the server's vmedia_sources or eject it. Reads kvm-hub's
// /hub/api/vmedia (services/kvm-hub/hub.py, the kvm-mcp virtual media tools; docs/BMC-VIRTUAL-MEDIA.md).
(function (root) {
  "use strict";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function cdDevice(status) {
    const devices = (status && status.devices) || [];
    return devices.find((device) => (device.media_types || []).some((type) => /^(CD|DVD)$/i.test(type))) || devices[0] || null;
  }

  function statusLine(status) {
    const cd = cdDevice(status);
    if (!cd) return "This BMC reports no virtual CD drive.";
    if (!cd.inserted) return "The virtual CD is empty.";
    const image = cd.image || (status.share && status.share.image);
    return "The virtual CD holds " + (image || "an image") + ".";
  }

  // The image field starts at the server's first source, so a person only adds the file name.
  function suggestedImage(server) {
    const sources = (server && server.sources) || [];
    return sources.length ? sources[0] : "";
  }

  function mountHint(server, canMount) {
    if (!server) return "";
    if (!(server.sources || []).length) {
      return "Mounting is off for " + server.server + ": list an image location as vmedia_sources in its section of the hub's bmc-targets.ini.";
    }
    if (!canMount) return "Only operators and admins can insert or eject an image.";
    return "The image must lie under " + server.sources.join(" or ") + ". Inserting it does not reboot the server or change its boot order.";
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { cdDevice, statusLine, suggestedImage, mountHint };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  const state = { servers: [], canMount: false, busy: false };

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showError(error) {
    $("vmedia-error").textContent = error ? String(error.message || error) : "";
    $("vmedia-error").hidden = !error;
  }

  function selected() {
    return state.servers.find((server) => server.server === $("vmedia-server").value) || state.servers[0] || null;
  }

  function renderControls() {
    const server = selected();
    const mountable = !!server && state.canMount && (server.sources || []).length > 0;
    $("vmedia-form").hidden = !mountable;
    $("vmedia-hint").textContent = mountHint(server, state.canMount);
    ["vmedia-mount", "vmedia-eject", "vmedia-read"].forEach((id) => { $(id).disabled = state.busy; });
  }

  async function readStatus() {
    const server = selected();
    if (!server) return;
    state.busy = true;
    renderControls();
    $("vmedia-status").textContent = "Asking " + server.server + "'s BMC…";
    try {
      $("vmedia-status").textContent = statusLine(await api("vmedia/" + encodeURIComponent(server.server)));
      showError(null);
    } catch (error) {
      $("vmedia-status").textContent = "";
      showError(error);
    }
    state.busy = false;
    renderControls();
  }

  async function act(action) {
    const server = selected();
    if (!server) return;
    const body = action === "mount" ? { action, image: $("vmedia-image").value.trim() } : { action };
    state.busy = true;
    renderControls();
    $("vmedia-status").textContent = action === "mount" ? "Inserting the image (the BMC can take a minute)…" : "Ejecting…";
    try {
      const result = await api("vmedia/" + encodeURIComponent(server.server), { method: "POST", body: JSON.stringify(body) });
      $("vmedia-status").textContent = action === "mount"
        ? "Inserted " + (result.image || body.image) + (result.note ? " (" + result.note + ")" : "") + "."
        : (result.note ? "Nothing to eject: " + result.note + "." : "Ejected.");
      showError(null);
    } catch (error) {
      $("vmedia-status").textContent = "";
      showError(error);
    }
    state.busy = false;
    renderControls();
  }

  function chooseServer() {
    $("vmedia-image").value = suggestedImage(selected());
    renderControls();
    readStatus();
  }

  async function load() {
    try {
      const data = await api("vmedia");
      state.servers = data.servers || [];
      state.canMount = !!data.can_mount;
    } catch (error) {
      if (error.status !== 401) showError(new Error("Virtual media is unavailable: " + error.message));
      return;
    }
    $("vmedia-card").hidden = !state.servers.length;
    const select = $("vmedia-server");
    select.replaceChildren();
    state.servers.forEach((server) => {
      const option = document.createElement("option");
      option.value = server.server;
      option.textContent = server.server;
      select.appendChild(option);
    });
    select.value = (state.servers.find((server) => (server.sources || []).length) || state.servers[0] || {}).server || "";
    chooseServer();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("vmedia-card")) return;
    $("vmedia-server").addEventListener("change", chooseServer);
    $("vmedia-read").addEventListener("click", readStatus);
    $("vmedia-mount").addEventListener("click", () => act("mount"));
    $("vmedia-eject").addEventListener("click", () => act("unmount"));
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
