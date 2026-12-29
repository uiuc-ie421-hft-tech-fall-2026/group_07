// Virtual CD controls in the console's BMC tab. The hub owns target allowlists and role checks.
(function (root) {
  "use strict";
  if (!root.document) return;
  const evidenceApi = root.KvmVmediaBootEvidence;
  const $ = (id) => root.document.getElementById(id);
  let servers = [];
  let canMount = false;
  let busy = false;
  let intentVersion = 0;
  let selectionVersion = 0;
  const staleBoot = {};
  let bootEvidenceActive = false;

  async function request(path, options) {
    const response = await root.fetch(path, Object.assign({ credentials: "same-origin",
      headers: { "Content-Type": "application/json" } }, options || {}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      error.data = data;
      throw error;
    }
    return data;
  }

  function selected() { return servers.find((item) => item.server === $("bmc-vmedia-server").value); }
  // The server the console has open (#console=x9-lab), so the CD controls start on the server being looked at.
  function consoleServer() {
    const match = /^#console=(.*)$/.exec(root.location && root.location.hash || "");
    if (!match) return null;
    try { return decodeURIComponent(match[1]); } catch { return null; }
  }
  function freshStateRequired(server) { return !!(server && staleBoot[server.server]); }

  function renderEvidence(evidence) {
    const list = $("bmc-vmedia-evidence");
    if (!list) return;
    list.replaceChildren();
    if (!evidence) {
      list.hidden = true;
      delete list.dataset.tone;
      return;
    }
    evidence.lines.forEach((line) => {
      const item = root.document.createElement("li");
      item.textContent = line;
      list.appendChild(item);
    });
    list.dataset.tone = evidence.tone;
    list.hidden = false;
  }

  function clearBootEvidence() {
    if (!bootEvidenceActive) return;
    bootEvidenceActive = false;
    renderEvidence(null);
    $("bmc-vmedia-status").textContent = "";
  }

  function applyBootEvidence(evidence) {
    bootEvidenceActive = true;
    const status = $("bmc-vmedia-status");
    status.textContent = evidence.headline;
    status.dataset.tone = evidence.tone;
    renderEvidence(evidence);
  }

  function controls() {
    const server = selected();
    const sources = server && server.sources || [];
    const needsFresh = freshStateRequired(server);
    let hint = !server ? "No BMC target is available." :
      !sources.length ? "Mounting is off until this target has vmedia_sources in bmc-targets.ini." :
      !canMount ? "An operator or admin can insert, eject and boot images." :
      "Allowed sources: " + sources.join(" or ") + ". Insert alone does not reboot; boot asks first.";
    if (needsFresh) {
      hint += " A boot attempt was submitted for this server. Insert, eject and boot stay disabled until " +
        "Refresh CD status completes successfully; independently check power and console state before any retry.";
    }
    $("bmc-vmedia-hint").textContent = hint;
    const intent = $("bmc-vmedia-intent");
    if (intent) {
      const showIntent = !!server && canMount && sources.length > 0;
      intent.hidden = !showIntent;
      intent.textContent = showIntent ? evidenceApi.bootIntentLine(server.server,
        $("bmc-vmedia-image").value.trim(), $("bmc-vmedia-efi").checked === true,
        $("bmc-vmedia-persistent").checked === true) : "";
    }
    $("bmc-vmedia-insert").disabled = busy || !canMount || !sources.length || needsFresh;
    $("bmc-vmedia-eject").disabled = busy || !canMount || !server || needsFresh;
    $("bmc-vmedia-boot").disabled = busy || !canMount || !sources.length || needsFresh;
    $("bmc-vmedia-refresh").disabled = busy || !server;
  }

  function noteIntentChanged() {
    intentVersion += 1;
    clearBootEvidence();
    controls();
  }

  function ticketFor(extra) {
    return Object.assign({ version: intentVersion }, extra || {});
  }

  function isCurrent(ticket) {
    return ticket && ticket.version === intentVersion;
  }

  function renderDriveStatus(result) {
    const devices = result.devices || [];
    const cds = devices.filter((device) =>
      (device.media_types || []).some((type) => /^(CD|DVD)$/i.test(type)));
    const cd = (cds.length ? cds.find((device) => device.inserted) || cds[0] : devices[0]);
    const unknown = cd && cd.inserted !== true && cd.inserted !== false;
    const state = cd && typeof cd.state === "string" && cd.state ? cd.state : "uncertain";
    const reason = cd && typeof cd.state_reason === "string" && cd.state_reason ? ": " + cd.state_reason : "";
    const status = $("bmc-vmedia-status");
    delete status.dataset.tone;
    status.textContent = !cd ? "No virtual CD drive reported." :
      unknown ? "The virtual CD state is " + state + reason + "." :
      cd.inserted ? "Inserted: " + (cd.image || result.share && result.share.image || "image") :
      "The virtual CD is empty.";
  }

  async function refresh() {
    const server = selected();
    if (!server || busy) return;
    const selection = selectionVersion;
    busy = true;
    controls();
    const status = $("bmc-vmedia-status");
    delete status.dataset.tone;
    status.textContent = "Checking virtual CD…";
    try {
      const result = await request("/api/bmc/virtual-media?server=" + encodeURIComponent(server.server));
      if (selection !== selectionVersion) return;
      bootEvidenceActive = false;
      renderEvidence(null);
      renderDriveStatus(result);
      delete staleBoot[server.server];
    } catch (error) {
      if (selection !== selectionVersion) return;
      status.textContent = "Virtual CD unavailable: " + error.message;
      status.dataset.tone = "fault";
    } finally {
      busy = false;
      controls();
      if (selection !== selectionVersion && selected() && !freshStateRequired(selected())) refresh();
    }
  }

  async function refreshAfterMediaChange(server, ticket, action) {
    try {
      const result = await request("/api/bmc/virtual-media?server=" + encodeURIComponent(server.server));
      if (!isCurrent(ticket)) return;
      renderDriveStatus(result);
    } catch (error) {
      if (!isCurrent(ticket)) return;
      $("bmc-vmedia-status").textContent = (action === "mount" ? "Insert command accepted" : "Eject command accepted") +
        ", but refreshing the drive failed: " + error.message;
      $("bmc-vmedia-status").dataset.tone = "warn";
    }
  }

  async function change(action) {
    const server = selected();
    if (!server || !canMount || busy) return;
    if (freshStateRequired(server)) {
      $("bmc-vmedia-status").textContent = "Refresh CD status successfully before another media change or boot attempt on " +
        server.server + "; never retry an uncertain boot automatically.";
      $("bmc-vmedia-status").dataset.tone = "warn";
      return;
    }
    const image = $("bmc-vmedia-image").value.trim();
    if (action !== "unmount" && !image) { $("bmc-vmedia-status").textContent = "Enter an ISO URL."; return; }
    const efi = $("bmc-vmedia-efi").checked === true;
    const persistent = $("bmc-vmedia-persistent").checked === true;
    const ticket = ticketFor({ server: server.server, action, image, efi, persistent });
    const description = action === "boot" ?
      evidenceApi.bootConfirmation(ticket.server, ticket.image, ticket.efi, ticket.persistent) :
      (action === "mount" ? "Insert " + ticket.image + " on " + ticket.server + "?" :
        "Eject the virtual CD on " + ticket.server + "?");
    if (!root.confirm(description)) return;
    busy = true;
    if (action === "boot") staleBoot[ticket.server] = true;
    bootEvidenceActive = false;
    renderEvidence(null);
    controls();
    $("bmc-vmedia-status").textContent = action === "boot" ?
      "Submitting one boot command; no automatic retry will follow." :
      action === "mount" ? "Inserting ISO…" : "Ejecting ISO…";
    delete $("bmc-vmedia-status").dataset.tone;
    let discarded = false;
    try {
      const result = await request("/api/bmc/virtual-media", { method: "POST", body: JSON.stringify({
        server: ticket.server, action, ...(action === "unmount" ? {} : { image: ticket.image }),
        ...(action === "boot" ? { efi: ticket.efi, persistent: ticket.persistent } : {}) }) });
      if (!isCurrent(ticket)) {
        discarded = true;
        return;
      }
      if (action === "boot") applyBootEvidence(evidenceApi.bootAcceptedEvidence(result, ticket));
      else {
        bootEvidenceActive = false;
        renderEvidence(null);
        await refreshAfterMediaChange(server, ticket, action);
        if (!isCurrent(ticket)) discarded = true;
      }
    } catch (error) {
      if (!isCurrent(ticket)) {
        discarded = true;
        return;
      }
      if (action === "boot") applyBootEvidence(evidenceApi.bootFailureEvidence(error, ticket));
      else {
        $("bmc-vmedia-status").textContent = "Virtual CD action failed: " + error.message;
        $("bmc-vmedia-status").dataset.tone = "fault";
      }
    } finally {
      busy = false;
      if (discarded) {
        const status = $("bmc-vmedia-status");
        status.textContent = action === "boot"
          ? "The previous virtual-media boot finished after the displayed server or boot intent changed; " +
            "its outcome was discarded. Refresh CD status before acting."
          : "The previous virtual-media action finished after the displayed server or intent changed; " +
            "its outcome was discarded. Refresh CD status before acting.";
        delete status.dataset.tone;
      }
      controls();
    }
  }

  root.document.addEventListener("DOMContentLoaded", async () => {
    if (!$("bmc-vmedia-server")) return;
    // Opening another server's console moves the CD controls to it, unless an action is still finishing.
    root.addEventListener && root.addEventListener("hashchange", () => {
      const select = $("bmc-vmedia-server");
      const open = consoleServer();
      if (busy || !open || open === select.value || !servers.some((item) => item.server === open)) return;
      select.value = open;
      serverChanged();
    });
    $("bmc-vmedia-server").addEventListener("change", () => serverChanged());
    function serverChanged() {
      selectionVersion += 1;
      intentVersion += 1;
      clearBootEvidence();
      const status = $("bmc-vmedia-status");
      delete status.dataset.tone;
      status.textContent = "";
      $("bmc-vmedia-efi").checked = false;
      $("bmc-vmedia-persistent").checked = false;
      const server = selected();
      $("bmc-vmedia-image").value = server && (server.sources || [])[0] || "";
      controls();
      if (busy) {
        status.textContent = "A virtual-media action is still finishing; refresh this server after it completes.";
        return;
      }
      refresh();
    }
    $("bmc-vmedia-image").addEventListener("input", noteIntentChanged);
    $("bmc-vmedia-efi").addEventListener("change", noteIntentChanged);
    $("bmc-vmedia-persistent").addEventListener("change", noteIntentChanged);
    $("bmc-vmedia-insert").addEventListener("click", () => change("mount"));
    $("bmc-vmedia-eject").addEventListener("click", () => change("unmount"));
    $("bmc-vmedia-boot").addEventListener("click", () => change("boot"));
    $("bmc-vmedia-refresh").addEventListener("click", refresh);
    try {
      const catalog = await request("/hub/api/vmedia");
      servers = catalog.servers || [];
      canMount = catalog.can_mount === true;
      const select = $("bmc-vmedia-server");
      servers.forEach((server) => {
        const option = root.document.createElement("option");
        option.value = server.server;
        option.textContent = server.server;
        select.add(option);
      });
      select.value = (servers.find((server) => server.server === consoleServer()) ||
        servers.find((server) => (server.sources || []).length) || servers[0] || {}).server || "";
      $("bmc-vmedia-image").value = selected() && (selected().sources || [])[0] || "";
      controls();
      refresh();
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD unavailable: " + error.message;
      controls();
    }
  });
})(typeof window !== "undefined" ? window : globalThis);
