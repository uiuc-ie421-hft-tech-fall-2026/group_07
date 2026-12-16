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
      !canMount ? "An operator or admin can insert and eject images." :
      "Allowed sources: " + sources.join(" or ");
    $("bmc-vmedia-insert").disabled = busy || !canMount || !sources.length;
    $("bmc-vmedia-eject").disabled = busy || !canMount || !server;
    $("bmc-vmedia-refresh").disabled = busy || !server;
  }

  async function refresh() {
    const server = selected();
    if (!server) return;
    $("bmc-vmedia-status").textContent = "Checking virtual CD…";
    try {
      const result = await request("/api/bmc/virtual-media?server=" + encodeURIComponent(server.server));
      const devices = result.devices || [];
      const cd = devices.find((device) => (device.media_types || []).some((type) => /^(CD|DVD)$/i.test(type))) || devices[0];
      $("bmc-vmedia-status").textContent = !cd ? "No virtual CD drive reported." :
        cd.inserted ? "Inserted: " + (cd.image || result.share && result.share.image || "image") : "The virtual CD is empty.";
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD unavailable: " + error.message;
    }
  }

  async function change(action) {
    const server = selected();
    if (!server || !canMount) return;
    const image = $("bmc-vmedia-image").value.trim();
    if (action === "mount" && !image) { $("bmc-vmedia-status").textContent = "Enter an ISO URL."; return; }
    const description = action === "mount" ? "Insert " + image + " on " + server.server : "Eject the virtual CD on " + server.server;
    if (!root.confirm(description + "?")) return;
    busy = true;
    controls();
    $("bmc-vmedia-status").textContent = action === "mount" ? "Inserting ISO…" : "Ejecting ISO…";
    try {
      await request("/api/bmc/virtual-media", { method: "POST", body: JSON.stringify({
        server: server.server, action, ...(action === "mount" ? { image } : {}) }) });
      await refresh();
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
      select.value = (servers.find((server) => (server.sources || []).length) || servers[0] || {}).server || "";
      $("bmc-vmedia-image").value = selected() && (selected().sources || [])[0] || "";
      controls();
      refresh();
    } catch (error) {
      $("bmc-vmedia-status").textContent = "Virtual CD unavailable: " + error.message;
      controls();
    }
  });
})(typeof window !== "undefined" ? window : globalThis);
