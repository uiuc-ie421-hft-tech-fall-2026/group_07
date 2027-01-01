// BMC virtual media on the Servers page: which image a server's virtual CD holds, and for operators
// a form to insert an ISO, eject it, or boot the server from it after an explicit confirmation.
// Reads kvm-hub's /hub/api/vmedia (services/kvm-hub/hub.py; docs/BMC-VIRTUAL-MEDIA.md).
(function (root) {
  "use strict";

  const evidenceApi = root.KvmVmediaBootEvidence ||
    (typeof require === "function" ? require("./vmedia_boot_evidence.js") : null);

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

  function controlHint(server, canMount, freshStateRequired) {
    const base = mountHint(server, canMount);
    if (!freshStateRequired) return base;
    const requirement = "A boot attempt was submitted for this server. Insert, eject and boot stay disabled " +
      "until Read the drive completes successfully; independently check power and console state before any retry.";
    return base ? base + " " + requirement : requirement;
  }

  const bootConfirmation = (...args) => evidenceApi.bootConfirmation(...args);
  const bootLine = (...args) => evidenceApi.bootLine(...args);
  const bootIntentLine = (...args) => evidenceApi.bootIntentLine(...args);

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { cdDevice, statusLine, suggestedImage, mountHint, controlHint,
      bootConfirmation, bootLine, bootIntentLine };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  const state = {
    servers: [],
    canMount: false,
    busy: false,
    intentVersion: 0,
    selectionVersion: 0,
    staleBoot: {},
    bootEvidenceActive: false,
  };

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function showError(error) {
    $("vmedia-error").textContent = error ? String(error.message || error) : "";
    $("vmedia-error").hidden = !error;
  }

  function selected() {
    return state.servers.find((server) => server.server === $("vmedia-server").value) || null;
  }

  function freshStateRequired(server) {
    return !!(server && state.staleBoot[server.server]);
  }

  function renderEvidence(evidence) {
    const list = $("vmedia-evidence");
    if (!list) return;
    list.replaceChildren();
    if (!evidence) {
      list.hidden = true;
      delete list.dataset.tone;
      return;
    }
    evidence.lines.forEach((line) => {
      const item = document.createElement("li");
      item.textContent = line;
      list.appendChild(item);
    });
    list.dataset.tone = evidence.tone;
    list.hidden = false;
  }

  function clearBootEvidence() {
    if (!state.bootEvidenceActive) return;
    state.bootEvidenceActive = false;
    renderEvidence(null);
    $("vmedia-status").textContent = "";
  }

  function applyBootEvidence(evidence) {
    state.bootEvidenceActive = true;
    $("vmedia-status").textContent = evidence.headline;
    renderEvidence(evidence);
    showError(null);
  }

  function renderControls() {
    const server = selected();
    const mountable = !!server && state.canMount && (server.sources || []).length > 0;
    const needsFresh = freshStateRequired(server);
    $("vmedia-form").hidden = !mountable;
    $("vmedia-hint").textContent = controlHint(server, state.canMount, needsFresh);
    const intent = $("vmedia-intent");
    if (intent) {
      intent.hidden = !mountable;
      intent.textContent = mountable ? bootIntentLine(server.server, $("vmedia-image").value.trim(),
        $("vmedia-efi").checked === true, $("vmedia-persistent").checked === true) : "";
    }
    $("vmedia-read").disabled = state.busy || !server;
    ["vmedia-mount", "vmedia-eject", "vmedia-boot"].forEach((id) => {
      $(id).disabled = state.busy || !mountable || needsFresh;
    });
  }

  function noteIntentChanged() {
    state.intentVersion += 1;
    clearBootEvidence();
    renderControls();
  }

  function ticketFor(extra) {
    return Object.assign({ version: state.intentVersion }, extra || {});
  }

  function isCurrent(ticket) {
    return ticket && ticket.version === state.intentVersion;
  }

  async function readStatus() {
    const server = selected();
    if (!server || state.busy) return;
    const selection = state.selectionVersion;
    state.busy = true;
    renderControls();
    $("vmedia-status").textContent = "Asking " + server.server + "'s BMC…";
    try {
      const status = await api("vmedia/" + encodeURIComponent(server.server));
      if (selection !== state.selectionVersion) return;
      state.bootEvidenceActive = false;
      renderEvidence(null);
      $("vmedia-status").textContent = statusLine(status);
      delete state.staleBoot[server.server];
      showError(null);
    } catch (error) {
      if (selection !== state.selectionVersion) return;
      $("vmedia-status").textContent = "";
      showError(error);
    } finally {
      state.busy = false;
      renderControls();
      // A focus change during a read needs the new drive's own status.
      // Never replay a mutation or clear a pending boot interlock here.
      if (selection !== state.selectionVersion && selected() && !freshStateRequired(selected())) readStatus();
    }
  }

  async function act(action) {
    const server = selected();
    if (!server || state.busy) return;
    if (freshStateRequired(server)) {
      showError(new Error("Read the drive successfully before another media change or boot attempt on " + server.server + "."));
      return;
    }
    const image = $("vmedia-image").value.trim();
    const body = action === "mount" ? { action, image } : { action };
    // Editing the form does not change what was sent, so the result still shows; switching server does.
    const selection = state.selectionVersion;
    state.busy = true;
    renderControls();
    $("vmedia-status").textContent = action === "mount"
      ? "Inserting the image (the BMC can take a minute)…" : "Ejecting…";
    try {
      const result = await api("vmedia/" + encodeURIComponent(server.server),
        { method: "POST", body: JSON.stringify(body) });
      if (selection !== state.selectionVersion) return;
      state.bootEvidenceActive = false;
      renderEvidence(null);
      $("vmedia-status").textContent = action === "mount"
        ? "Inserted " + (result.image || body.image) + (result.note ? " (" + result.note + ")" : "") + "."
        : (result.note ? "Nothing to eject: " + result.note + "." : "Ejected.");
      showError(null);
    } catch (error) {
      if (selection !== state.selectionVersion) return;
      $("vmedia-status").textContent = "";
      showError(error);
    } finally {
      state.busy = false;
      renderControls();
    }
  }

  async function boot() {
    const server = selected();
    if (!server || state.busy) return;
    const image = $("vmedia-image").value.trim();
    const efi = $("vmedia-efi").checked === true;
    const persistent = $("vmedia-persistent").checked === true;
    if (!image) {
      showError(new Error("Enter an ISO URL first."));
      return;
    }
    if (freshStateRequired(server)) {
      showError(new Error("Read the drive successfully before another boot attempt on " + server.server +
        "; never retry an uncertain boot automatically."));
      return;
    }
    const ticket = ticketFor({ server: server.server, image, efi, persistent });
    // The confirmation and the submitted body use this same captured ticket.  A later server,
    // image or intent edit cannot silently rebind the mutation to different displayed values.
    if (!root.confirm(bootConfirmation(ticket.server, ticket.image, ticket.efi, ticket.persistent))) return;
    state.busy = true;
    state.staleBoot[ticket.server] = true;
    state.bootEvidenceActive = false;
    renderEvidence(null);
    renderControls();
    showError(null);
    $("vmedia-status").textContent = "Submitting one boot command for " + ticket.server +
      "; no automatic retry will follow.";
    let discarded = false;
    try {
      const result = await api("vmedia/" + encodeURIComponent(ticket.server), { method: "POST",
        body: JSON.stringify({ action: "boot", image: ticket.image, efi: ticket.efi, persistent: ticket.persistent }) });
      if (!isCurrent(ticket)) {
        discarded = true;
        return;
      }
      applyBootEvidence(evidenceApi.bootAcceptedEvidence(result, ticket));
    } catch (error) {
      if (!isCurrent(ticket)) {
        discarded = true;
        return;
      }
      applyBootEvidence(evidenceApi.bootFailureEvidence(error, ticket));
    } finally {
      state.busy = false;
      if (discarded) {
        $("vmedia-status").textContent = "The previous virtual-media action finished after the displayed server " +
          "or boot intent changed; its outcome was discarded. Read the drive before acting.";
      }
      renderControls();
    }
  }

  function chooseServer() {
    state.selectionVersion += 1;
    state.intentVersion += 1;
    clearBootEvidence();
    showError(null);
    $("vmedia-status").textContent = "";
    $("vmedia-efi").checked = false;
    $("vmedia-persistent").checked = false;
    $("vmedia-image").value = suggestedImage(selected());
    renderControls();
    if (!selected()) return;
    if (state.busy) {
      $("vmedia-status").textContent = "A virtual-media action is still finishing; read this server after it completes.";
      return;
    }
    readStatus();
  }

  function followFocus(name) {
    const select = $("vmedia-server");
    const match = name ? state.servers.find((server) => server.server === name) :
      state.servers.find((server) => (server.sources || []).length) || state.servers[0];
    $("vmedia-card").hidden = !match;
    const next = match?.server || "";
    if (select.value === next && state.selectionVersion) return;
    select.value = next;
    chooseServer();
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
    const hash = root.location?.hash || "";
    let focus = root.kvmServerFocus;
    if (!focus && hash.startsWith("#server-")) {
      try { focus = decodeURIComponent(hash.slice("#server-".length)); }
      catch { focus = hash; }
    }
    followFocus(focus);
    document.addEventListener("servers:focus", (event) => followFocus(event.detail?.server));
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("vmedia-card")) return;
    $("vmedia-server").addEventListener("change", chooseServer);
    $("vmedia-image").addEventListener("input", noteIntentChanged);
    $("vmedia-efi").addEventListener("change", noteIntentChanged);
    $("vmedia-persistent").addEventListener("change", noteIntentChanged);
    $("vmedia-read").addEventListener("click", readStatus);
    $("vmedia-mount").addEventListener("click", () => act("mount"));
    $("vmedia-eject").addEventListener("click", () => act("unmount"));
    $("vmedia-boot").addEventListener("click", boot);
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
