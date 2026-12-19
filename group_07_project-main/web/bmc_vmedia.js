// Virtual CD controls in the console's BMC tab. The hub owns target allowlists and role checks.
(function (root) {
  "use strict";
  if (!root.document) return;
  const $ = (id) => root.document.getElementById(id);
  let servers = [];
  let canMount = false;
  let busy = false;

  async function request(path, options) {
    const response = await root.fetch(path, Object.assign({ credentials: "same-origin",
      headers: { "Content-Type": "application/json" } }, options || {}));
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || "HTTP " + response.status);
    return data;
  }

  function selected() { return servers.find((item) => item.server === $("bmc-vmedia-server").value); }
  function controls() {
    const server = selected();
    const sources = server && server.sources || [];
    $("bmc-vmedia-hint").textContent = !server ? "No BMC target is available." :
      !sources.length ? "Mounting is off until this target has vmedia_sources in bmc-targets.ini." :
      !canMount ? "An operator or admin can insert, eject and boot images." :
      "Allowed sources: " + sources.join(" or ") + ". Insert alone does not reboot; boot asks first.";
    $("bmc-vmedia-insert").disabled = busy || !canMount || !sources.length;
    $("bmc-vmedia-eject").disabled = busy || !canMount || !server;
    $("bmc-vmedia-boot").disabled = busy || !canMount || !sources.length;
    $("bmc-vmedia-refresh").disabled = busy || !server;
  }

  // Accepted commands are not a booted operating system; only the console can show that.
  function bootMessage(result) {
    const mount = result.mount || {};
    const boot = result.boot_device || {};
    const power = result.power || {};
    const action = power.action === "on" ? "power-on" : power.action || "power action";
    const media = mount.inserted === true ? (mount.image || result.image || "the image") + " is inserted" :
      "the BMC did not confirm the image is inserted";
    return "The BMC accepted the boot sequence: " + media + ", a " +
      (boot.persistent ? "persistent" : "one-time") + " CD boot override" + (boot.efi ? " with UEFI requested" : "") +
      " is set, and power was " + (power.power_before || result.power_before || "unknown") + " before the " + action +
      ". Watch the console to confirm that the image actually boots.";
  }

  async function refresh() {
    const server = selected();
    if (!server) return;
    $("bmc-vmedia-status").textContent = "Checking virtual CD…";
    try {
      const result = await request("/api/bmc/virtual-media?server=" + encodeURIComponent(server.server));
      const devices = result.devices || [];
      const cds = devices.filter((device) =>
        (device.media_types || []).some((type) => /^(CD|DVD)$/i.test(type)));
      const cd = (cds.length ? cds.find((device) => device.inserted) || cds[0] : devices[0]);
      const unknown = cd && cd.inserted !== true && cd.inserted !== false;
      const state = cd && typeof cd.state === "string" && cd.state ? cd.state : "uncertain";
      const reason = cd && typeof cd.state_reason === "string" && cd.state_reason ? ": " + cd.state_reason : "";
      $("bmc-vmedia-status").textContent = !cd ? "No virtual CD drive reported." :
        unknown ? "The virtual CD state is " + state + reason + "." :
        cd.inserted ? "Inserted: " + (cd.image || result.share && result.share.image || "image") :
        "The virtual CD is empty.";
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD unavailable: " + error.message;
    }
  }

  async function change(action) {
    const server = selected();
    if (!server || !canMount) return;
    const image = $("bmc-vmedia-image").value.trim();
    if (action !== "unmount" && !image) { $("bmc-vmedia-status").textContent = "Enter an ISO URL."; return; }
    const efi = $("bmc-vmedia-efi").checked === true;
    const persistent = $("bmc-vmedia-persistent").checked === true;
    const description = action === "boot" ?
      "Boot " + server.server + " from " + image + " NOW?\n\nThe hub will insert the image, set a " +
      (persistent ? "persistent" : "one-time") + " CD boot override" + (efi ? " (UEFI requested)" : "") +
      ", then power the server on if it is off or HARD RESET it if it is on. " +
      "Any running operating system will be interrupted. The hub does not write the server's disk; " +
      "what the image does after it boots is the image's own behavior." :
      (action === "mount" ? "Insert " + image + " on " + server.server + "?" :
        "Eject the virtual CD on " + server.server + "?");
    if (!root.confirm(description)) return;
    busy = true;
    controls();
    $("bmc-vmedia-status").textContent = action === "boot" ?
      "Inserting the ISO, setting CD boot, and powering on or resetting…" :
      action === "mount" ? "Inserting ISO…" : "Ejecting ISO…";
    try {
      const result = await request("/api/bmc/virtual-media", { method: "POST", body: JSON.stringify({
        server: server.server, action, ...(action === "unmount" ? {} : { image }),
        ...(action === "boot" ? { efi, persistent } : {}) }) });
      if (action === "boot") $("bmc-vmedia-status").textContent = bootMessage(result);
      else await refresh();
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD action failed: " + error.message;
    } finally {
      busy = false;
      controls();
    }
  }

  root.document.addEventListener("DOMContentLoaded", async () => {
    if (!$("bmc-vmedia-server")) return;
    $("bmc-vmedia-server").addEventListener("change", () => {
      const server = selected();
      $("bmc-vmedia-image").value = server && (server.sources || [])[0] || "";
      controls();
      refresh();
    });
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
      select.value = (servers.find((server) => (server.sources || []).length) ||
        servers[0] || {}).server || "";
      $("bmc-vmedia-image").value = selected() && (selected().sources || [])[0] || "";
      controls();
      refresh();
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD unavailable: " + error.message;
      controls();
    }
  });
})(typeof window !== "undefined" ? window : globalThis);
