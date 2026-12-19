// BMC virtual media on the Servers page: which image a server's virtual CD holds, and for operators
// a form to insert an ISO, eject it, or boot the server from it after an explicit confirmation.
// Reads kvm-hub's /hub/api/vmedia (services/kvm-hub/hub.py; docs/BMC-VIRTUAL-MEDIA.md).
(function (root) {
  "use strict";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function cdDevice(status) {
    const devices = (status && status.devices) || [];
    const cds = devices.filter((device) => (device.media_types || []).some((type) => /^(CD|DVD)$/i.test(type)));
    if (cds.length) return cds.find((device) => device.inserted) || cds[0];
    return devices[0] || null;
  }

  function statusLine(status) {
    const cd = cdDevice(status);
    if (!cd) return "This BMC reports no virtual CD drive.";
    if (cd.inserted !== true && cd.inserted !== false) {
      const state = typeof cd.state === "string" && cd.state ? cd.state : "uncertain";
      const reason = typeof cd.state_reason === "string" && cd.state_reason ? ": " + cd.state_reason : "";
      return "The virtual CD state is " + state + reason + ".";
    }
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
      return "Mounting is off for " + server.server +
        ": list an image location as vmedia_sources in its section of the hub's bmc-targets.ini.";
    }
    if (!canMount) return "Only operators and admins can insert, eject or boot an image.";
    return "The image must lie under " + server.sources.join(" or ") +
      ". Inserting it alone does not reboot the server or change its boot order; " +
      "Boot this image now does both after confirmation.";
  }

  function bootConfirmation(server, image, efi, persistent) {
    return "Boot " + server + " from " + image + " NOW?\n\n" +
      "The hub will insert the image, set a " + (persistent ? "persistent" : "one-time") + " CD boot override" +
      (efi ? " (UEFI requested)" : "") + ", then power the server on if it is off or HARD RESET it if it is on. " +
      "Any running operating system will be interrupted. The hub does not write the server's disk; " +
      "what the image does after it boots is the image's own behavior.";
  }

  // The answer means the BMC accepted the commands, never that the ISO actually booted: only the screen shows that.
  function bootLine(result) {
    const mount = (result && result.mount) || {};
    const boot = (result && result.boot_device) || {};
    const power = (result && result.power) || {};
    const image = mount.image || result && result.image || "the image";
    const media = mount.inserted === true ? image + " is inserted" : "the BMC did not confirm the image is inserted";
    const override = (boot.persistent ? "a persistent" : "a one-time") + " CD boot override" +
      (boot.efi ? " with UEFI requested" : "") + " is set";
    const action = power.action === "on" ? "power-on" : power.action || "power action";
    const before = power.power_before || result && result.power_before || "unknown";
    return "The BMC accepted the boot sequence: " + media + ", " + override + ", and power was " + before +
      " before the " + action + ". Watch the server's screen to confirm that the image actually boots.";
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { cdDevice, statusLine, suggestedImage, mountHint, bootConfirmation, bootLine };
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
    ["vmedia-mount", "vmedia-eject", "vmedia-read", "vmedia-boot"].forEach((id) => { $(id).disabled = state.busy; });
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
    $("vmedia-status").textContent = action === "mount"
      ? "Inserting the image (the BMC can take a minute)…" : "Ejecting…";
    try {
      const result = await api("vmedia/" + encodeURIComponent(server.server),
        { method: "POST", body: JSON.stringify(body) });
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

  async function boot() {
    const server = selected();
    if (!server) return;
    const image = $("vmedia-image").value.trim();
    const efi = $("vmedia-efi").checked === true;
    const persistent = $("vmedia-persistent").checked === true;
    if (!image) {
      showError(new Error("Enter an ISO URL first."));
      return;
    }
    if (!root.confirm(bootConfirmation(server.server, image, efi, persistent))) return;
    state.busy = true;
    renderControls();
    showError(null);
    $("vmedia-status").textContent = "Inserting the image, setting CD boot, and powering on or resetting " +
      server.server + "…";
    try {
      const result = await api("vmedia/" + encodeURIComponent(server.server), { method: "POST",
        body: JSON.stringify({ action: "boot", image, efi, persistent }) });
      $("vmedia-status").textContent = bootLine(result);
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
    select.value = (state.servers.find((server) => (server.sources || []).length) ||
      state.servers[0] || {}).server || "";
    chooseServer();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("vmedia-card")) return;
    $("vmedia-server").addEventListener("change", chooseServer);
    $("vmedia-read").addEventListener("click", readStatus);
    $("vmedia-mount").addEventListener("click", () => act("mount"));
    $("vmedia-eject").addEventListener("click", () => act("unmount"));
    $("vmedia-boot").addEventListener("click", boot);
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
