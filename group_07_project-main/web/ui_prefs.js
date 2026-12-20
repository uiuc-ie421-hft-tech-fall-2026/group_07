// Per-browser UI preferences and the Settings panel behind the gear button.
//
// Every page loads this first (a plain, non-deferred script in <head>), so the
// preferences are known before anything paints or starts polling.
//
// Stable API (other scripts and the performance work depend on these names):
//
//   window.uiPrefs.get(name)          one preference's current value
//   window.uiPrefs.all()              a copy of every preference
//   window.uiPrefs.set(name, value)   change one (invalid values are ignored)
//   window.uiPrefs.update({...})      change several at once
//   window.uiPrefs.reset()            back to the defaults
//   window.uiPrefs.reducedMotion()    perfMode, or the system's prefers-reduced-motion
//   window.uiPrefs.formatTempC(c, u)  format a Celsius value in °C or °F (defaults to tempUnit)
//
//   document event "kvm-ui-prefs"     CustomEvent (bubbles to window), detail {prefs, changed: [names]};
//                                     fired after every change, including one made in
//                                     another tab of the same browser.
//   document event "kvm-temp-unit"    CustomEvent (bubbles to window), detail {unit: "C" | "F"};
//                                     fired whenever tempUnit changes.
//
// Preferences (defaults in DEFAULTS):
//   rackView      "dashboard" | "2d" | "3d"   the home page's view: the servers dashboard (the
//                               default), the 2D rack elevation or the 3D aisle
//   perfMode      boolean       performance mode: no 3D, no animations or
//                               transitions, and slower polling (polling code reads
//                               uiPrefs.get("perfMode"))
//   landing       "rack" | "console" | "servers"   what "/" opens without a #view
//   showUnplaced  boolean       list servers that have no rack position beside the rack
//   tempUnit      "C" | "F"     client-side temperature display unit (backend and BMC
//                               thresholds stay strictly in Celsius)
//
// Stored in localStorage under "kvm-ui-prefs" as {"v": 1, "prefs": {...}, "home": "dashboard"}.
// An older "rack-view-mode" value is moved in once. Before the dashboard, 2D was the default and
// was stored like a choice, so a stored "2d" without "home" is read once as the dashboard.
// Unreadable JSON falls back to the defaults.
// These are conveniences only: nothing here changes what the server allows.
//
// The panel's Hub section is not a preference: it shows settings kept on the hub for every
// console (GET/PUT /hub/api/console/settings) and the screen read rate limits from the hub
// agent config (GET/PUT /hub/api/agent), which only an admin may change.
(function (root) {
  "use strict";
  const STORAGE_KEY = "kvm-ui-prefs";
  const VERSION = 1;
  const LEGACY_RACK_KEY = "rack-view-mode";
  const EVENT = "kvm-ui-prefs";
  const TEMP_UNIT_EVENT = "kvm-temp-unit";
  const HOME = "dashboard";  // marks prefs stored since the dashboard became the default
  const DEFAULTS = Object.freeze({ rackView: "dashboard", perfMode: false, landing: "rack", showUnplaced: true, tempUnit: "C" });
  const CHOICES = { rackView: ["dashboard", "2d", "3d"], landing: ["rack", "console", "servers"], tempUnit: ["C", "F"] };

  function normalizeTempUnit(unit) {
    if (typeof unit !== "string") return "C";
    const cleaned = unit.trim().toUpperCase();
    return cleaned === "F" || cleaned === "°F" ? "F" : "C";
  }

  function convertTempC(valueC, unit) {
    if (typeof valueC !== "number" || !Number.isFinite(valueC)) return null;
    return normalizeTempUnit(unit) === "F" ? (valueC * 9) / 5 + 32 : valueC;
  }

  function formatTempC(valueC, unit) {
    const resolved = normalizeTempUnit(unit);
    const converted = convertTempC(valueC, resolved);
    if (converted === null) return "";
    const rounded = Math.round(converted * 10) / 10;
    const text = Number.isInteger(rounded) ? String(rounded) : rounded.toFixed(1);
    return text + (resolved === "F" ? " °F" : " °C");
  }

  function valid(name, value) {
    if (!(name in DEFAULTS)) return false;
    if (CHOICES[name]) return CHOICES[name].includes(value);
    return typeof value === typeof DEFAULTS[name];
  }

  function clean(raw) {
    const prefs = { ...DEFAULTS };
    if (raw && typeof raw === "object") {
      for (const name of Object.keys(DEFAULTS)) if (valid(name, raw[name])) prefs[name] = raw[name];
    }
    return prefs;
  }

  // storage: a localStorage-like object (or null); target: where the change event goes;
  // media: matchMedia, for prefers-reduced-motion.
  function createUiPrefs(storage, target, media) {
    // keep: write a migrated value back (not when another tab's write is being read).
    function read(keep = true) {
      let text = null;
      try { text = storage ? storage.getItem(STORAGE_KEY) : null; } catch (error) { text = null; }
      if (text != null) {
        try {
          const parsed = JSON.parse(text);
          const prefs = clean(parsed && parsed.v === VERSION ? parsed.prefs : null);
          if (parsed && parsed.v === VERSION && parsed.home !== HOME && prefs.rackView === "2d") {
            prefs.rackView = HOME;
            if (keep) write(prefs);
          }
          return prefs;
        } catch (error) {
          return { ...DEFAULTS };
        }
      }
      // First run with this module: take over the rack page's older setting (its 2D was the default).
      const prefs = { ...DEFAULTS };
      let legacy = null;
      try { legacy = storage ? storage.getItem(LEGACY_RACK_KEY) : null; } catch (error) { legacy = null; }
      if (legacy === "2d" || legacy === "3d") {
        prefs.rackView = legacy === "3d" ? "3d" : HOME;
        write(prefs);
        try { storage.removeItem(LEGACY_RACK_KEY); } catch (error) { /* keep going */ }
      }
      return prefs;
    }
    function write(prefs) {
      try { if (storage) storage.setItem(STORAGE_KEY, JSON.stringify({ v: VERSION, prefs, home: HOME })); } catch (error) {
        /* private mode or full storage: the change still applies to this page */
      }
    }
    let prefs = read();

    function emit(changed) {
      if (!changed.length || !target || typeof target.dispatchEvent !== "function") return;
      const Event = root.CustomEvent || (typeof CustomEvent === "function" ? CustomEvent : null);
      if (!Event) return;
      // bubbles: listeners on window (web/poll.js, servers.js) hear it as well as those on document
      target.dispatchEvent(new Event(EVENT, { bubbles: true, detail: { prefs: { ...prefs }, changed } }));
      if (changed.includes("tempUnit")) {
        target.dispatchEvent(new Event(TEMP_UNIT_EVENT, { bubbles: true, detail: { unit: prefs.tempUnit } }));
      }
    }
    function apply(next) {
      const changed = Object.keys(DEFAULTS).filter((name) => next[name] !== prefs[name]);
      prefs = next;
      if (changed.length) write(prefs);
      emit(changed);
      return changed;
    }
    const api = {
      STORAGE_KEY, EVENT, TEMP_UNIT_EVENT, DEFAULTS,
      get: (name) => prefs[name],
      all: () => ({ ...prefs }),
      formatTempC: (valueC, unit) => formatTempC(valueC, unit === undefined ? prefs.tempUnit : unit),
      convertTempC: (valueC, unit) => convertTempC(valueC, unit === undefined ? prefs.tempUnit : unit),
      set(name, value) {
        if (!valid(name, value)) return false;
        return apply({ ...prefs, [name]: value }).length > 0;
      },
      update(values) {
        const next = { ...prefs };
        for (const [name, value] of Object.entries(values || {})) if (valid(name, value)) next[name] = value;
        return apply(next);
      },
      reset() { return apply({ ...DEFAULTS }); },
      reducedMotion() {
        if (prefs.perfMode) return true;
        try { return !!(media && media("(prefers-reduced-motion: reduce)").matches); } catch (error) { return false; }
      },
      // Another tab wrote the key: take its values without writing them back.
      reload() {
        const next = read(false);
        const changed = Object.keys(DEFAULTS).filter((name) => next[name] !== prefs[name]);
        prefs = next;
        emit(changed);
        return changed;
      },
    };
    return api;
  }

  // --- the Settings panel ------------------------------------------------------------

  const PANEL_HTML = `
    <div class="ui-settings-head"><h2 id="ui-settings-title">Settings</h2>
      <button type="button" class="icon-btn ui-settings-close" data-close aria-label="Close settings">×</button></div>
    <p class="ui-settings-note">Saved in this browser only.</p>
    <fieldset class="ui-settings-field"><legend>Home view <small>applies now</small></legend>
      <label><input type="radio" name="ui-rackView" value="dashboard"> Dashboard</label>
      <label><input type="radio" name="ui-rackView" value="2d"> 2D rack elevation</label>
      <label><input type="radio" name="ui-rackView" value="3d"> 3D aisle</label>
      <small class="ui-settings-hint" data-perf-hint hidden>Performance mode turns the 3D view off.</small>
    </fieldset>
    <label class="ui-settings-check"><input type="checkbox" name="ui-perfMode">
      <span>Performance mode <small>no 3D and no motion now; slower status polling from the next load</small></span></label>
    <label class="ui-settings-check"><input type="checkbox" name="ui-showUnplaced">
      <span>Show unplaced servers beside the rack <small>applies now</small></span></label>
    <label class="ui-settings-field ui-settings-select"><span>Home page <small>next time you open the console</small></span>
      <select name="ui-landing">
        <option value="rack">Home view</option><option value="console">Console</option><option value="servers">Servers</option>
      </select></label>
    <fieldset class="ui-settings-field"><legend>Temperature unit <small>applies now; display only</small></legend>
      <label><input type="radio" name="ui-tempUnit" value="C"> Celsius (°C)</label>
      <label><input type="radio" name="ui-tempUnit" value="F"> Fahrenheit (°F)</label>
    </fieldset>
    <div class="ui-settings-actions"><button type="button" class="btn-text" data-reset>Reset to defaults</button></div>
    <fieldset class="ui-settings-field" data-hub-settings><legend>Hub <small>saved on the hub for every console; an admin changes these</small></legend>
      <label class="ui-settings-check"><input type="checkbox" name="hub-view_only_wake" disabled>
        <span>Let view-only consoles wake a sleeping display <small>The console's Wake button sends one Shift tap. Off by default: waking can raise a server's power draw or change its fan curve by changing its power state.</small></span></label>
      <small class="ui-settings-hint" data-hub-status role="status"></small>
      <label class="ui-settings-field ui-settings-number"><span>Screen reads an hour <small>all servers, 0 to 600 (0 = never call the model)</small></span>
        <input type="number" name="hub-screen_max_per_hour" min="0" max="600" step="1" disabled /></label>
      <label class="ui-settings-field ui-settings-number"><span>Seconds between screen reads <small>per server, 0 to 3600</small></span>
        <input type="number" name="hub-screen_min_interval_s" min="0" max="3600" step="1" disabled /></label>
      <div class="ui-settings-actions"><button type="button" class="btn-text" data-hub-screen-save hidden disabled>Save screen limits</button></div>
      <small class="ui-settings-hint" data-hub-screen-status role="status"></small>
    </fieldset>`;

  // --- hub settings: kept on the hub (services/kvm-hub/console_settings.py and agent.py) ---

  const HUB_SETTINGS_URL = "/hub/api/console/settings";
  const AGENT_SETTINGS_URL = "/hub/api/agent";
  const SCREEN_SETTINGS_EVENT = "kvm-screen-settings";
  const SCREEN_LIMITS = Object.freeze({
    SCREEN_MAX_PER_HOUR: Object.freeze({ min: 0, max: 600 }),
    SCREEN_MIN_INTERVAL_S: Object.freeze({ min: 0, max: 3600 }),
  });

  function parseScreenLimit(raw, bounds) {
    const text = String(raw == null ? "" : raw).trim();
    if (!/^\d+$/.test(text)) return null;
    const value = Number(text);
    if (!Number.isSafeInteger(value) || value < bounds.min || value > bounds.max) return null;
    return String(value);
  }

  // section: the panel's [data-hub-settings] fieldset; fetchFn: fetch; target: document (optional,
  // receives SCREEN_SETTINGS_EVENT after screen rate limits are saved). Any signed-in role sees the
  // settings; only an admin's controls are enabled, and the hub refuses anyone else's change.
  function setupHubSettings(section, fetchFn, target) {
    const box = section.querySelector('[name="hub-view_only_wake"]');
    const status = section.querySelector("[data-hub-status]");
    const maxHourInput = section.querySelector('[name="hub-screen_max_per_hour"]');
    const minIntervalInput = section.querySelector('[name="hub-screen_min_interval_s"]');
    const saveScreenBtn = section.querySelector("[data-hub-screen-save]");
    const screenStatus = section.querySelector("[data-hub-screen-status]") || status;
    const hasScreen = !!(maxHourInput && minIntervalInput && saveScreenBtn);
    let canChange = false;
    let busy = false;
    let canChangeScreen = false;
    let screenBusy = false;
    let screenRevision = null;
    let savedScreen = { maxPerHour: "", minInterval: "" };
    function show(values, note) {
      box.checked = values.view_only_wake === true;
      canChange = values.can_change === true;
      box.disabled = !canChange;
      status.textContent = note || (canChange ? "" : "Only an admin can change this.");
    }
    function setScreenDisabled(disabled) {
      if (!hasScreen) return;
      maxHourInput.disabled = disabled;
      minIntervalInput.disabled = disabled;
      saveScreenBtn.disabled = disabled;
    }
    function showScreen(data, note) {
      if (!hasScreen) return;
      const config = (data && data.config) || {};
      savedScreen = {
        maxPerHour: config.SCREEN_MAX_PER_HOUR == null ? "" : String(config.SCREEN_MAX_PER_HOUR),
        minInterval: config.SCREEN_MIN_INTERVAL_S == null ? "" : String(config.SCREEN_MIN_INTERVAL_S),
      };
      maxHourInput.value = savedScreen.maxPerHour;
      minIntervalInput.value = savedScreen.minInterval;
      if (config.REVISION !== undefined) screenRevision = config.REVISION;
      if (data && data.role !== undefined) canChangeScreen = data.role === "admin";
      saveScreenBtn.hidden = !canChangeScreen;
      setScreenDisabled(!canChangeScreen);
      screenStatus.textContent = note || (canChangeScreen ? "" : "Only an admin can change screen limits.");
    }
    function emitScreenSaved(config) {
      if (!target || typeof target.dispatchEvent !== "function") return;
      const Event = root.CustomEvent || (typeof CustomEvent === "function" ? CustomEvent : null);
      if (!Event) return;
      target.dispatchEvent(new Event(SCREEN_SETTINGS_EVENT, {
        bubbles: true,
        detail: {
          max_per_hour: Number(config.SCREEN_MAX_PER_HOUR),
          min_interval_s: Number(config.SCREEN_MIN_INTERVAL_S),
        },
      }));
    }
    async function call(url, options) {
      const response = await fetchFn(url, { credentials: "same-origin", ...options });
      let data = null;
      try { data = await response.json(); } catch (error) { data = null; }
      if (!response.ok || !data || typeof data !== "object") {
        const error = new Error((data && data.error) || `HTTP ${response.status}`);
        error.status = response.status;
        throw error;
      }
      return data;
    }
    async function refreshConsole() {
      if (busy) return;
      try {
        show(await call(HUB_SETTINGS_URL, {}));
      } catch (error) {
        box.disabled = true;
        status.textContent = `Could not read the hub's settings: ${error.message}`;
      }
    }
    async function refreshScreen() {
      if (!hasScreen || screenBusy) return;
      try {
        showScreen(await call(AGENT_SETTINGS_URL, {}));
      } catch (error) {
        setScreenDisabled(true);
        saveScreenBtn.hidden = true;
        screenStatus.textContent = `Could not read screen limits: ${error.message}`;
      }
    }
    async function refresh() {
      await Promise.all([refreshConsole(), refreshScreen()]);
    }
    async function change() {
      if (busy || !canChange) return;
      const wanted = box.checked;
      busy = true;
      box.disabled = true;
      status.textContent = "Saving…";
      try {
        show(await call(HUB_SETTINGS_URL, { method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ view_only_wake: wanted }) }), "Saved on the hub.");
      } catch (error) {
        box.checked = !wanted;
        box.disabled = !canChange;
        status.textContent = `Not saved: ${error.message}`;
      } finally {
        busy = false;
      }
    }
    async function saveScreen() {
      if (!hasScreen || screenBusy || !canChangeScreen) return;
      const maxPerHour = parseScreenLimit(maxHourInput.value, SCREEN_LIMITS.SCREEN_MAX_PER_HOUR);
      const minInterval = parseScreenLimit(minIntervalInput.value, SCREEN_LIMITS.SCREEN_MIN_INTERVAL_S);
      if (maxPerHour === null || minInterval === null) {
        screenStatus.textContent = "Enter whole numbers: 0 to 600 reads an hour, 0 to 3600 s between reads.";
        return;
      }
      const payload = { SCREEN_MAX_PER_HOUR: maxPerHour, SCREEN_MIN_INTERVAL_S: minInterval };
      if (screenRevision != null) payload.REVISION = screenRevision;
      screenBusy = true;
      setScreenDisabled(true);
      screenStatus.textContent = "Saving…";
      try {
        const result = await call(AGENT_SETTINGS_URL, { method: "PUT", headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload) });
        showScreen({ config: result.config }, "Screen limits saved.");
        emitScreenSaved(result.config || payload);
      } catch (error) {
        if (error.status === 409) {
          try {
            showScreen(await call(AGENT_SETTINGS_URL, {}),
              "Not saved: settings changed elsewhere; reloaded latest values.");
          } catch (reloadError) {
            setScreenDisabled(!canChangeScreen);
            screenStatus.textContent = `Not saved: ${error.message}`;
          }
        } else {
          maxHourInput.value = savedScreen.maxPerHour;
          minIntervalInput.value = savedScreen.minInterval;
          setScreenDisabled(!canChangeScreen);
          screenStatus.textContent = `Not saved: ${error.message}`;
        }
      } finally {
        screenBusy = false;
      }
    }
    box.addEventListener("change", change);
    if (hasScreen) saveScreenBtn.addEventListener("click", saveScreen);
    return { refresh, change, saveScreen };
  }

  function applyDocument(prefs, doc) {
    const html = doc.documentElement;
    if (html && html.classList) html.classList.toggle("perf-mode", !!prefs.get("perfMode"));
  }

  function setupPanel(prefs, doc) {
    const button = doc.getElementById("ui-settings-btn");
    if (!button) return;
    const panel = doc.createElement("div");
    panel.id = "ui-settings";
    panel.className = "ui-settings";
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-modal", "true");
    panel.setAttribute("aria-labelledby", "ui-settings-title");
    panel.hidden = true;
    panel.innerHTML = PANEL_HTML;
    doc.body.append(panel);
    button.setAttribute("aria-controls", "ui-settings");
    button.setAttribute("aria-expanded", "false");

    const field = (name) => panel.querySelector(`[name="ui-${name}"]`);
    function sync() {
      const values = prefs.all();
      for (const radio of panel.querySelectorAll('[name="ui-rackView"]')) {
        radio.checked = radio.value === (values.perfMode && values.rackView === "3d" ? "dashboard" : values.rackView);
        radio.disabled = values.perfMode && radio.value === "3d";
      }
      for (const radio of panel.querySelectorAll('[name="ui-tempUnit"]')) {
        radio.checked = radio.value === values.tempUnit;
      }
      panel.querySelector("[data-perf-hint]").hidden = !values.perfMode;
      field("perfMode").checked = values.perfMode;
      field("showUnplaced").checked = values.showUnplaced;
      field("landing").value = values.landing;
    }
    panel.addEventListener("change", (event) => {
      const name = (event.target.name || "").replace(/^ui-/, "");
      if (!(name in DEFAULTS)) return;
      prefs.set(name, event.target.type === "checkbox" ? event.target.checked : event.target.value);
    });
    panel.querySelector("[data-reset]").addEventListener("click", () => prefs.reset());
    doc.addEventListener(EVENT, sync);
    const fetchFn = typeof root.fetch === "function" ? root.fetch.bind(root) : null;
    const hub = fetchFn ? setupHubSettings(panel.querySelector("[data-hub-settings]"), fetchFn, doc) : null;
    if (!hub) panel.querySelector("[data-hub-settings]").hidden = true;

    const focusable = () => [...panel.querySelectorAll("button, input, select")].filter((node) => !node.disabled);
    function open() {
      sync();
      if (hub) hub.refresh();
      panel.hidden = false;
      button.setAttribute("aria-expanded", "true");
      (focusable()[1] || focusable()[0])?.focus();
    }
    function close(restore = true) {
      if (panel.hidden) return;
      panel.hidden = true;
      button.setAttribute("aria-expanded", "false");
      if (restore) button.focus();
    }
    button.addEventListener("click", () => (panel.hidden ? open() : close()));
    panel.querySelector("[data-close]").addEventListener("click", () => close());
    panel.addEventListener("keydown", (event) => {
      if (event.key === "Escape") { event.preventDefault(); close(); return; }
      if (event.key !== "Tab") return;
      const nodes = focusable();
      if (!nodes.length) return;
      const first = nodes[0], last = nodes[nodes.length - 1];
      if (event.shiftKey && doc.activeElement === first) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && doc.activeElement === last) { event.preventDefault(); first.focus(); }
    });
    doc.addEventListener("pointerdown", (event) => {
      if (!panel.hidden && !panel.contains(event.target) && !button.contains(event.target)) close(false);
    });
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { createUiPrefs, setupHubSettings, DEFAULTS, STORAGE_KEY, LEGACY_RACK_KEY, EVENT,
      TEMP_UNIT_EVENT, normalizeTempUnit, convertTempC, formatTempC,
      HUB_SETTINGS_URL, AGENT_SETTINGS_URL, SCREEN_SETTINGS_EVENT, SCREEN_LIMITS };
  }
  if (typeof document !== "undefined" && root && !root.uiPrefs) {
    let storage = null;
    try { storage = root.localStorage; } catch (error) { storage = null; }
    const prefs = createUiPrefs(storage, document, root.matchMedia ? root.matchMedia.bind(root) : null);
    root.uiPrefs = prefs;
    applyDocument(prefs, document);
    document.addEventListener(EVENT, () => applyDocument(prefs, document));
    root.addEventListener("storage", (event) => { if (event.key === STORAGE_KEY) prefs.reload(); });
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", () => setupPanel(prefs, document));
    } else {
      setupPanel(prefs, document);
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
