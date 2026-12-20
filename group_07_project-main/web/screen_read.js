// Screen reading on the Servers page: each server's last reading (state, summary, when) next to the
// frame it was read from, and for operators a Read screen button. Reads kvm-hub's /hub/api/screen
// (services/kvm-hub/hub.py, screen_read.py, the kvm-mcp read_screen tool; docs/SCREEN-READING.md).
(function (root) {
  "use strict";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  const STATE_LABELS = {
    bios_post: "Firmware self-test (POST)",
    bios_setup: "BIOS setup",
    boot_menu: "Boot menu",
    bootloader: "Bootloader (GRUB)",
    kernel_boot: "OS booting",
    kernel_panic: "Kernel panic",
    login_prompt: "Login prompt",
    desktop: "Logged-in desktop or shell",
    os_installer: "OS installer",
    blank_or_asleep: "Blank or asleep",
    error_screen: "Error screen",
    unknown: "Unknown",
  };
  // Tones for the card's border: a fault, something to look at, or fine.
  const STATE_TONES = { kernel_panic: "fault", error_screen: "fault", unknown: "warn", blank_or_asleep: "warn" };

  function stateLabel(state) {
    return STATE_LABELS[state] || "Unknown";
  }

  function stateTone(reading) {
    if (!reading) return "empty";
    return STATE_TONES[reading.state] || "ok";
  }

  function headline(reading) {
    if (!reading) return "Not read yet.";
    return stateLabel(reading.state) + ": " + (reading.summary || "");
  }

  function ago(iso, now) {
    const then = Date.parse(iso || "");
    if (!Number.isFinite(then)) return "";
    const seconds = Math.max(0, Math.round(((now || Date.now()) - then) / 1000));
    if (seconds < 60) return seconds + " s ago";
    if (seconds < 3600) return Math.round(seconds / 60) + " min ago";
    if (seconds < 86400) return Math.round(seconds / 3600) + " h ago";
    return Math.round(seconds / 86400) + " d ago";
  }

  function metaLine(reading, now) {
    if (!reading) return "";
    const parts = [];
    const when = ago(reading.read_at, now);
    if (when) parts.push("Read " + when);
    if (reading.source) parts.push("from the " + reading.source);
    if (reading.method === "local") parts.push("recognised on the hub, no model");
    else if (reading.method === "model") parts.push("by " + (reading.model || reading.provider || "the model"));
    if (typeof reading.confidence === "number" && reading.method === "model" && reading.state !== "unknown") {
      parts.push("confidence " + Math.round(reading.confidence * 100) + "%");
    }
    if (reading.cached && !reading.stale) parts.push("same frame as before (cached)");
    if (reading.stale) parts.push("an earlier reading: the screen model is rate limited");
    return parts.join(" · ");
  }

  function fieldLines(reading) {
    const fields = (reading && reading.fields) || {};
    const lines = [];
    if (fields.selected_item) lines.push("Selected: " + fields.selected_item);
    if (fields.panic_reason) lines.push("Panic: " + fields.panic_reason);
    if ((fields.error_codes || []).length) lines.push("Codes: " + fields.error_codes.join(", "));
    if (fields.hostname) lines.push("Host name: " + fields.hostname);
    return lines;
  }

  function frameUrl(server, reading) {
    const version = (reading && reading.frame && reading.frame.sha256 || "").slice(0, 12) || (reading && reading.read_at) || "";
    return "/hub/api/screen/" + encodeURIComponent(server) + "/frame?v=" + encodeURIComponent(version);
  }

  // The model in use: the one set, else the one the provider picked (OpenAI with no model set takes
  // its Luna model), else the one the selected reading names when it came from the same provider.
  function modelName(settings, reading) {
    if (settings.effective_model || settings.model) return settings.effective_model || settings.model;
    if (reading && reading.provider === settings.provider && reading.model) return reading.model;
    return "the " + settings.provider + " default";
  }

  function settingsLine(settings, reading) {
    if (!settings) return "";
    if (settings.provider === "off") {
      return "No screen model is set up: only blank screens are recognised. Pick a provider on the Hub page, or set SCREEN_PROVIDER.";
    }
    if (!settings.vision) {
      return "The " + settings.provider + " endpoint's model cannot read images: set SCREEN_MODEL to a vision model it serves.";
    }
    return "Screen model: " + modelName(settings, reading) + " (" + settings.provider + "), at most " +
      settings.max_per_hour + " reads an hour (" + (settings.model_calls_last_hour || 0) + " used) and one per server every " +
      settings.min_interval_s + " s. Blank screens and frames read before cost nothing. Edit limits in Settings or on the Hub page.";
  }

  function readHint(canRead) {
    return canRead ? "" : "Only operators and admins can read a screen: it may call the model.";
  }

  // What GET /hub/api/screen returns, for the selected server only. Readings hold the frame's hash and
  // size, never its bytes.
  function rawJson(server, settings, canRead) {
    if (!server) return "";
    return JSON.stringify({ servers: [server], settings: settings || null, can_read: !!canRead }, null, 2);
  }

  const SERVER_NAME = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$/;  // bmc-targets.ini names, as rack.js and dashboard.js
  const CONSOLE_LABELS = { control: "Take control", view: "Open console (view only)" };

  // The server's BMC console on the home page (#console=<name>, as the rack view and the dashboard open
  // it). View only when its access in bmc-targets.ini is read (kvm-bmc-video passes no input then) or
  // the person is a viewer (canControl false: the console refuses a viewer's keyboard and mouse).
  // An older hub that does not say the access gets "Take control"; the console still enforces it.
  function consoleLink(entry, canControl) {
    if (!entry || !SERVER_NAME.test(entry.server || "")) return null;
    const viewOnly = !canControl || (typeof entry.access === "string" && !["control", "full"].includes(entry.access));
    return { href: "/#console=" + encodeURIComponent(entry.server), viewOnly,
      key: viewOnly ? "view" : "control", label: CONSOLE_LABELS[viewOnly ? "view" : "control"] };
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { stateLabel, stateTone, headline, ago, metaLine, fieldLines, frameUrl, modelName, settingsLine,
      readHint, rawJson, consoleLink, CONSOLE_LABELS };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  const state = { servers: [], settings: null, canRead: false, busy: false };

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

  // Buttons keep one width across their labels (page_controls.js, which the Servers page loads first).
  function setLabel(button, labels, current) {
    if (root.kvmControls) root.kvmControls.setLabel(button, labels, current);
    else button.textContent = labels[current];
  }

  function showError(error) {
    $("screen-error").textContent = error ? String(error.message || error) : "";
    $("screen-error").hidden = !error;
  }

  function selected() {
    return state.servers.find((server) => server.server === $("screen-server").value) || state.servers[0] || null;
  }

  function render() {
    const server = selected();
    const reading = server && server.reading;
    $("screen-card").dataset.state = stateTone(reading);
    $("screen-state").textContent = headline(reading);
    $("screen-meta").textContent = metaLine(reading);
    const fields = fieldLines(reading);
    $("screen-fields").textContent = fields.join(" · ");
    $("screen-fields").hidden = !fields.length;
    const lines = (reading && reading.text_lines) || [];
    $("screen-text").textContent = lines.join("\n");
    $("screen-text-box").hidden = !lines.length;
    const frame = $("screen-frame");
    frame.hidden = !(server && server.has_frame);
    if (server && server.has_frame) {
      frame.src = frameUrl(server.server, reading);
      frame.alt = "The screen of " + server.server + " when it was last read";
    }
    renderSettings(state.settings, reading);
    const raw = rawJson(server, state.settings, state.canRead);
    if ($("screen-raw").textContent !== raw) $("screen-raw-copied").textContent = "";
    $("screen-raw").textContent = raw;
    $("screen-raw-box").hidden = !server;
    $("screen-hint").textContent = readHint(state.canRead);
    $("screen-read").hidden = !state.canRead;
    $("screen-read").disabled = state.busy || !server;
    const link = consoleLink(server, state.canRead);
    const open = $("screen-console");
    open.hidden = !link;
    if (link) {
      open.setAttribute("href", link.href);
      setLabel(open, CONSOLE_LABELS, link.key);
      open.title = (link.viewOnly ? "Watch " : "Use the keyboard and mouse of ") + server.server + " in its BMC console";
    }
  }

  function renderSettings(settings, reading) {
    const node = $("screen-settings");
    const line = settingsLine(settings, reading);
    const marker = "Hub page.";
    const at = settings && settings.provider !== "off" && settings.vision ? line.lastIndexOf(marker) : -1;
    if (at < 0) {
      node.replaceChildren();
      node.textContent = line;
      return;
    }
    const lead = document.createElement("span");
    lead.textContent = line.slice(0, at);
    const link = document.createElement("a");
    link.setAttribute("href", "/hub.html");
    link.textContent = "Hub page";
    const tail = document.createElement("span");
    tail.textContent = ".";
    node.textContent = "";
    node.replaceChildren(lead, link, tail);
  }

  async function refreshSettings(event) {
    const detail = event && event.detail;
    if (state.settings && detail) {
      if (Number.isInteger(detail.max_per_hour)) state.settings.max_per_hour = detail.max_per_hour;
      if (Number.isInteger(detail.min_interval_s)) state.settings.min_interval_s = detail.min_interval_s;
      render();
    }
    const fresh = await api("screen").catch(() => null);
    if (fresh && fresh.settings) {
      state.settings = fresh.settings;
      render();
    }
  }

  async function copyRaw() {
    const text = $("screen-raw").textContent;
    try {
      await root.navigator.clipboard.writeText(text);
      $("screen-raw-copied").textContent = "Copied.";
    } catch (error) {
      $("screen-raw-copied").textContent = "Copying is blocked here: select the text and copy it.";
    }
  }

  async function readNow() {
    const server = selected();
    if (!server || state.busy || !state.canRead) return;
    state.busy = true;
    render();
    $("screen-meta").textContent = "Reading " + server.server + "'s screen (the BMC can take a few seconds)…";
    try {
      const result = await api("screen/" + encodeURIComponent(server.server), { method: "POST", body: "{}" });
      if (result.server !== server.server || (result.reading?.server && result.reading.server !== server.server)) {
        throw new Error("Screen result belongs to another server.");
      }
      server.reading = result.reading;
      if (!result.reading?.rate_limited) server.has_frame = !!result.reading?.frame;
      showError(null);
      // The read may have called the model: show the calls used now, not those from the page load.
      const fresh = await api("screen").catch(() => null);
      if (fresh && fresh.settings) state.settings = fresh.settings;
    } catch (error) {
      if (selected() === server) showError(error);
    }
    state.busy = false;
    render();
  }

  async function load() {
    let data;
    try {
      data = await api("screen");
    } catch (error) {
      if (error.status !== 401) showError(new Error("Screen reading is unavailable: " + error.message));
      return;
    }
    state.servers = data.servers || [];
    state.settings = data.settings || null;
    state.canRead = !!data.can_read;
    $("screen-card").hidden = !state.servers.length;
    const select = $("screen-server");
    const previous = select.value;
    select.replaceChildren();
    state.servers.forEach((server) => {
      const option = document.createElement("option");
      option.value = server.server;
      option.textContent = server.server;
      select.appendChild(option);
    });
    // The server the Servers page is focused on (servers.js, #server-<name>) comes first.
    const focus = typeof root.kvmServerFocus === "string" ? root.kvmServerFocus : null;
    select.value = (state.servers.find((server) => server.server === focus) ||
      state.servers.find((server) => server.server === previous) ||
      state.servers.find((server) => server.reading) || state.servers[0] || {}).server || "";
    render();
  }

  // Focusing the page on another server shows that server's screen.
  function follow(event) {
    const name = event && event.detail && event.detail.server;
    if (!name || !state.servers.some((server) => server.server === name)) return;
    showError(null);
    $("screen-server").value = name;
    render();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!$("screen-card")) return;
    $("screen-server").addEventListener("change", () => { showError(null); render(); });
    $("screen-read").addEventListener("click", readNow);
    $("screen-raw-box").addEventListener("toggle", () => { $("screen-raw-copied").textContent = ""; });
    $("screen-raw-copy").addEventListener("click", copyRaw);
    document.addEventListener("servers:focus", follow);
    document.addEventListener("kvm-screen-settings", refreshSettings);
    load();
  });
})(typeof window !== "undefined" ? window : globalThis);
