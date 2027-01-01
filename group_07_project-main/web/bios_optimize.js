// The BIOS page (bios.html): read a server's BIOS settings, record them from BIOS setup, compare
// them with a profile, propose the change plan for approval, and follow plans through to Verify.
// Data from kvm-hub's /hub/api/bios (services/kvm-hub/bios_optimize.py).
(function (root) {
  "use strict";

  const STATE_LABELS = {
    preview: "Preview", awaiting_approval: "Waiting for approval", approved: "Approved", declined: "Declined",
    expired: "Expired", superseded: "Replaced", withdrawn: "Withdrawn", blocked: "Blocked", applying: "Writing…",
    apply_failed: "Stopped", pending_reboot: "Pending reset", verified: "Verified", mismatch: "Not in effect",
  };
  const ITEM_LABELS = {
    ok: "Already set", change: "Change", unknown: "Not known", unsupported: "Not on this board",
    ambiguous: "Several matches", read_only: "Read-only",
  };

  function planStateLabel(state) { return STATE_LABELS[state] || String(state || "?"); }

  function planTone(state) {
    if (state === "verified") return "ok";
    if (["mismatch", "apply_failed", "blocked"].includes(state)) return "fault";
    if (["awaiting_approval", "approved", "pending_reboot", "applying"].includes(state)) return "warn";
    return "";
  }

  function itemStatusLabel(status) { return ITEM_LABELS[status] || String(status || "?"); }

  function valueLabel(value) {
    if (value === null || value === undefined || value === "") return "—";
    return String(value).replace(/_/g, " ");
  }

  // A pending canonical value beside its current one. When the BMC's raw pending value is not one
  // the catalog understands, say so rather than treating it as absent or applied.
  function pendingLabel(setting) {
    if (!setting || !Object.prototype.hasOwnProperty.call(setting, "pending_raw")) return "—";
    if (setting.pending !== undefined && setting.pending !== null) return valueLabel(setting.pending);
    return `unknown (${JSON.stringify(setting.pending_raw)})`;
  }

  // What the "Current settings" lede says about where the values came from.
  function sourceLine(settings) {
    if (!settings) return "";
    if (settings.source === "redfish") {
      const pending = Object.keys(settings.pending || {}).length;
      return `Live from the BMC's Redfish BIOS attributes (${settings.attribute_count || 0} attributes` +
        (settings.bios_version ? `, BIOS ${settings.bios_version}` : "") +
        (settings.registry ? ", with its attribute registry" : ", no attribute registry") + ")" +
        (pending ? `. ${pending} change(s) already pending at the next reset.` : ".");
    }
    if (settings.source === "record") {
      const record = settings.record || {};
      return `From a record by ${record.recorded_by || "?"} at ${isoTime(record.recorded_at)}` +
        (record.bios_version ? `, BIOS ${record.bios_version}` : "") +
        (record.reviewed ? "." : ". The agent read these from the screen; nobody has confirmed them yet.");
    }
    return settings.note || "No settings known for this server.";
  }

  function isoTime(seconds) {
    if (!seconds) return "?";
    return new Date(seconds * 1000).toISOString().replace("T", " ").slice(0, 16) + " UTC";
  }

  // The body of POST bios/servers/<server>/record from the form's values; blanks are left out.
  function recordPayload(values, version, note) {
    const settings = {};
    for (const [key, value] of Object.entries(values || {})) if (value) settings[key] = value;
    const body = { settings };
    if (version && version.trim()) body.bios_version = version.trim();
    if (note && note.trim()) body.note = note.trim();
    return body;
  }

  function changeLine(change) {
    if (change.check_only) return `${change.label}: not recorded; check it is ${valueLabel(change.to)}`;
    const raw = change.attribute ? ` (${change.attribute}: ${JSON.stringify(change.raw_from)} → ` +
      `${JSON.stringify(change.raw_to)})` : "";
    return `${change.label}: ${valueLabel(change.from)} → ${valueLabel(change.to)}${raw}`;
  }

  function summaryLine(plan) {
    const changes = (plan.changes || []).length;
    if (plan.source && plan.source.kind === "none") {
      return "No settings are known for this server yet: record them from BIOS setup first.";
    }
    if (!changes) return "Nothing to change: the settings already match this profile.";
    const how = plan.method === "redfish"
      ? "After approval they are written to the BMC's pending settings and take effect at the next reset."
      : "After approval a person follows the checklist below in BIOS setup; the hub sends nothing itself.";
    return `${changes} change(s) for ${plan.server}. ${how}`;
  }

  // Which actions a plan card offers.
  function planActions(plan) {
    const actions = [];
    if (plan.state === "awaiting_approval") actions.push("withdraw");
    const verifiable = plan.method === "redfish"
      ? ["pending_reboot", "verified", "mismatch", "apply_failed"] : ["approved", "verified", "mismatch"];
    if (verifiable.includes(plan.state)) actions.push("verify");
    if (["pending_reboot", "verified", "mismatch", "apply_failed", "approved"].includes(plan.state) &&
        (plan.changes || []).some((c) => c.from && !c.check_only)) actions.push("rollback");
    return actions;
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { planStateLabel, planTone, itemStatusLabel, valueLabel, pendingLabel, sourceLine, recordPayload,
      changeLine, summaryLine, planActions };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  const $ = (id) => document.getElementById(id);
  // `settings` and `preview` hold what is on screen and the server (and profile) it belongs to; actions
  // post those, never whatever the dropdowns say now. The generations drop replies for a left selection.
  const state = { data: null, settings: null, preview: null, recordInputs: {}, timer: null,
    serverGen: 0, readGen: 0, previewGen: 0 };

  function el(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function row(...cells) {
    const tr = el("tr");
    for (const cell of cells) {
      const td = el("td");
      if (cell && typeof cell === "object") td.append(cell); else td.textContent = cell === undefined ? "" : cell;
      tr.append(td);
    }
    return tr;
  }

  function showError(error) {
    const box = $("bios-error");
    if (!box) return;
    box.textContent = error ? (error.message || String(error)) : "";
    box.hidden = !error;
  }

  async function api(path, options = {}) {
    const init = { credentials: "same-origin", ...options };
    if (options.body !== undefined) {
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(options.body);
    }
    const response = await fetch("/hub/api/" + path, init);
    let body = {};
    try { body = await response.json(); } catch (_) { body = {}; }
    if (response.status === 401 && root.location) {
      root.location.href = "/login.html?next=" + encodeURIComponent("/bios.html");
    }
    if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
    return body;
  }

  function option(value, label) {
    const node = el("option", label);
    node.value = value;
    return node;
  }

  function renderMode() {
    const mode = state.data.mode || {};
    $("bios-mode-text").textContent = mode.enabled
      ? `On (turned on by ${mode.changed_by || "?"}): plans can be proposed.`
      : "Off: settings can be read and compared, but no plan can be proposed. An admin turns it on.";
    const toggle = $("bios-mode-toggle");
    toggle.textContent = mode.enabled ? "Turn off" : "Turn on";
    toggle.disabled = false;
  }

  function renderSelectors() {
    const server = $("bios-server");
    const previous = server.value;
    server.replaceChildren(...(state.data.servers || []).map((s) => option(s.name, s.name +
      (s.redfish_detected ? " (Redfish)" : s.record ? " (recorded)" : ""))));
    if (previous) server.value = previous;
    if (!server.value && state.data.servers && state.data.servers.length) server.value = state.data.servers[0].name;
    if (previous && server.value !== previous) serverChanged();  // the selected server is gone
    const profile = $("bios-profile");
    if (!profile.children.length) {
      profile.replaceChildren(...Object.entries(state.data.profiles || {}).map(([key, p]) => option(key, p.label)));
      profile.value = profile.children.length ? profile.children[0].value : "";
    }
    const has = Boolean(state.data.servers && state.data.servers.length);
    $("bios-read").disabled = !has;
    $("bios-preview").disabled = !has;
    renderProfileAbout();
  }

  function renderProfileAbout() {
    const profile = (state.data.profiles || {})[$("bios-profile").value];
    $("bios-profile-about").textContent = profile ? profile.about : "";
  }

  function renderRecordForm(record) {
    const body = $("bios-record-body");
    state.recordInputs = {};
    body.replaceChildren();
    for (const [key, setting] of Object.entries(state.data.settings || {})) {
      const select = el("select", null, "bios-select");
      select.append(option("", "—"), ...setting.choices.map((choice) => option(choice, valueLabel(choice))));
      select.value = (record && record.settings && record.settings[key]) || "";
      state.recordInputs[key] = select;
      body.append(row(setting.label, select, el("span", setting.aptio.path.concat(setting.aptio.item).join(" > "),
        "bios-mono")));
    }
  }

  function clearPreview() {
    state.previewGen += 1;
    state.preview = null;
    $("bios-plan-summary").textContent = "Compare a server with a profile to see what would change.";
    $("bios-plan-warnings").replaceChildren();
    $("bios-plan-body").replaceChildren();
    $("bios-plan-steps").replaceChildren();
    $("bios-plan-steps").hidden = true;
    $("bios-propose").disabled = true;
    $("bios-propose-status").textContent = "";
  }

  function serverChanged() {
    state.serverGen += 1;
    state.readGen += 1;
    state.settings = null;
    state.recordInputs = {};
    $("bios-source").textContent = "Pick a server and read its settings.";
    $("bios-settings-body").replaceChildren();
    $("bios-record-body").replaceChildren();
    $("bios-record-version").value = "";
    $("bios-record-note").value = "";
    $("bios-record-status").textContent = "";
    clearPreview();
    showError(null);
  }

  function profileChanged() {
    renderProfileAbout();
    clearPreview();
  }

  function renderSettings(settings, server) {
    state.settings = { server, data: settings };
    $("bios-source").textContent = sourceLine(settings);
    const body = $("bios-settings-body");
    body.replaceChildren();
    for (const [key, setting] of Object.entries(state.data.settings || {})) {
      const found = (settings.settings || {})[key];
      let where = settings.source === "record" ? "recorded" : "";
      if (found && found.attribute) {
        where = `${found.attribute} = ${JSON.stringify(found.raw)}`;
        if (Object.prototype.hasOwnProperty.call(found, "pending_raw")) {
          where += `; pending ${JSON.stringify(found.pending_raw)}`;
        }
      }
      if (found && found.status === "ambiguous") where = "several attributes: " + (found.candidates || []).join(", ");
      if (found && found.status === "missing") where = "not on this board";
      body.append(row(setting.label, valueLabel(found && found.value), pendingLabel(found),
        el("span", where, "bios-mono")));
    }
    renderRecordForm(settings.record);
  }

  function renderPreview(plan, server, profile) {
    state.preview = { server, profile };
    $("bios-plan-summary").textContent = summaryLine(plan);
    const warnings = $("bios-plan-warnings");
    warnings.replaceChildren(...(plan.warnings || []).map((w) => {
      const li = el("li", w.text);
      li.dataset.severity = w.severity;
      return li;
    }), ...(plan.notes || []).map((n) => el("li", n)));
    $("bios-plan-body").replaceChildren(...(plan.items || []).map((item) => row(
      item.label, valueLabel(item.current), pendingLabel(item), valueLabel(item.target), itemStatusLabel(item.status),
      `${item.importance}: ${item.why}`)));
    const steps = $("bios-plan-steps");
    steps.hidden = !plan.steps;
    steps.replaceChildren(...(plan.steps || []).map((step) => stepItem(step, null)));
    const canPropose = Boolean(plan.mode_enabled && (plan.changes || []).length);
    $("bios-propose").disabled = !canPropose;
    $("bios-propose-status").textContent = plan.mode_enabled ? "" :
      (plan.changes || []).length ? "Turn BIOS optimize mode on to propose this plan." : "";
  }

  function stepItem(step, plan) {
    const li = el("li");
    li.dataset.done = step.done ? "true" : "false";
    li.append(el("div", step.text));
    if (step.how && step.how.length) li.append(el("div", "Keys: " + step.how.join(" · "), "bios-how"));
    if (step.check) li.append(el("div", "Check: " + step.check, "bios-how"));
    if (step.done) li.append(el("div", `Done by ${step.done_by || "?"}` + (step.note ? `: ${step.note}` : ""),
      "bios-note"));
    if (plan && ["approved", "mismatch"].includes(plan.state)) {
      const button = el("button", step.done ? "Undo" : "Mark done", "btn");
      button.type = "button";
      button.addEventListener("click", () => planAction(plan.id, "step", { step: step.n, done: !step.done }));
      li.append(button);
    }
    return li;
  }

  function renderPlans() {
    const box = $("bios-plans");
    const plans = state.data.plans || [];
    const wanted = root.location && new URLSearchParams(root.location.search || "").get("plan");
    if (!plans.length) {
      box.replaceChildren(el("p", "No plans yet.", "bios-note"));
      return;
    }
    box.replaceChildren(...plans.map((plan) => {
      const card = el("article", null, "bios-plan");
      card.dataset.tone = planTone(plan.state);
      if (wanted && wanted === plan.id) card.dataset.highlight = "true";
      const profile = plan.profile ? ((state.data.profiles || {})[plan.profile] || {}).label || plan.profile
        : `roll back ${plan.rollback_of}`;
      const head = el("div", null, "bios-actions");
      head.append(el("strong", `${plan.server} · ${profile}`), el("span", planStateLabel(plan.state), "bios-pill"),
        el("span", `${plan.method === "redfish" ? "Redfish" : "checklist"} · ${plan.id} · ${isoTime(plan.created_at)}`,
          "bios-mono"));
      head.children[1].dataset.tone = planTone(plan.state);
      card.append(head);
      if (plan.detail) card.append(el("p", plan.detail));
      const changes = el("ul", null, "bios-warnings");
      changes.append(...(plan.changes || []).map((c) => el("li", changeLine(c))));
      card.append(changes);
      const serious = (plan.warnings || []).filter((w) => w.severity !== "info");
      if (serious.length) {
        const list = el("ul", null, "bios-warnings");
        list.append(...serious.map((w) => { const li = el("li", w.text); li.dataset.severity = w.severity; return li; }));
        card.append(list);
      }
      if (plan.steps && ["approved", "mismatch", "verified"].includes(plan.state)) {
        const steps = el("ol", null, "bios-steps");
        steps.append(...plan.steps.map((step) => stepItem(step, plan)));
        card.append(steps);
      }
      if (plan.verification) {
        const results = plan.verification.results || [];
        card.append(el("p", `Verified by ${plan.verification.by} at ${isoTime(plan.verification.at)}: ` +
          results.map((r) => `${r.id} ${r.status}`).join(", "), "bios-note"));
      }
      const actions = el("div", null, "bios-actions");
      if (plan.state === "awaiting_approval" && plan.conversation) {
        const link = el("a", "Approve or decline on the Hub page", "btn");
        link.href = "/hub.html?conversation=" + encodeURIComponent(plan.conversation);
        actions.append(link);
      }
      const labels = { withdraw: "Withdraw", verify: "Verify", rollback: "Propose rollback" };
      for (const action of planActions(plan)) {
        const button = el("button", labels[action], "btn");
        button.type = "button";
        button.addEventListener("click", () => planAction(plan.id, action === "withdraw" ? "cancel" : action, {}));
        actions.append(button);
      }
      card.append(actions);
      return card;
    }));
  }

  async function planAction(id, action, body) {
    try {
      await api(`bios/plans/${id}/${action}`, { method: "POST", body });
      showError(null);
    } catch (error) {
      showError(error);
    }
    await load();
  }

  async function load() {
    try {
      state.data = await api("bios");
      renderMode();
      renderSelectors();
      renderPlans();
      showError(null);
    } catch (error) {
      showError(error);
    }
    schedule();
  }

  function schedule() {
    if (typeof setTimeout !== "function") return;
    if (state.timer && typeof clearTimeout === "function") clearTimeout(state.timer);
    const busy = (state.data && state.data.plans || []).some((p) => ["awaiting_approval", "applying"].includes(p.state));
    state.timer = setTimeout(() => { if (!document.hidden) load(); else schedule(); }, busy ? 10000 : (typeof window !== "undefined" && window.kvmPoll ? window.kvmPoll.delay(60000) : 60000));
  }

  async function readSettings() {
    const server = $("bios-server").value;
    const gen = ++state.readGen;
    $("bios-source").textContent = `Reading ${server}…`;
    try {
      const settings = await api(`bios/servers/${encodeURIComponent(server)}/settings`);
      if (gen !== state.readGen) return;
      renderSettings(settings, server);
      showError(null);
    } catch (error) {
      if (gen !== state.readGen) return;
      $("bios-source").textContent = "";
      showError(error);
    }
  }

  async function preview() {
    const server = $("bios-server").value;
    const profile = $("bios-profile").value;
    clearPreview();
    const gen = state.previewGen;
    $("bios-plan-summary").textContent = `Comparing ${server}…`;
    try {
      const { plan } = await api(`bios/servers/${encodeURIComponent(server)}/preview`,
        { method: "POST", body: { profile } });
      if (gen !== state.previewGen) return;
      renderPreview(plan, server, profile);
      showError(null);
    } catch (error) {
      if (gen !== state.previewGen) return;
      $("bios-plan-summary").textContent = "";
      showError(error);
    }
  }

  async function propose() {
    const shown = state.preview;
    if (!shown) return;
    const button = $("bios-propose");
    button.disabled = true;
    try {
      const { plan } = await api("bios/plans", { method: "POST",
        body: { server: shown.server, profile: shown.profile } });
      if (state.preview === shown) {
        $("bios-propose-status").textContent = plan.state === "blocked" ? plan.detail
          : `Plan ${plan.id} is waiting for an admin's approval on the Hub page.`;
        showError(null);
      }
    } catch (error) {
      if (state.preview === shown) {
        showError(error);
        button.disabled = false;
      }
    }
    await load();
  }

  async function saveRecord() {
    const server = state.settings && state.settings.server;
    const gen = state.serverGen;
    const values = {};
    for (const [key, select] of Object.entries(state.recordInputs)) values[key] = select.value;
    const body = recordPayload(values, $("bios-record-version").value, $("bios-record-note").value);
    if (!server || !Object.keys(body.settings).length) {
      $("bios-record-status").textContent = server ? "Pick at least one value you saw in BIOS setup."
        : "Read this server's settings first, then pick the values you saw.";
      return;
    }
    try {
      const { record } = await api(`bios/servers/${encodeURIComponent(server)}/record`, { method: "POST", body });
      if (gen !== state.serverGen) return;
      $("bios-record-status").textContent = `Saved record ${record.id} (${Object.keys(record.settings).length} settings).`;
      showError(null);
      await readSettings();
    } catch (error) {
      if (gen === state.serverGen) showError(error);
    }
  }

  async function toggleMode() {
    try {
      await api("bios/mode", { method: "PUT", body: { enabled: !(state.data.mode || {}).enabled } });
      showError(null);
    } catch (error) {
      showError(error);
    }
    await load();
  }

  document.addEventListener("DOMContentLoaded", async () => {
    if (!$("bios-server")) return;
    $("bios-mode-toggle").addEventListener("click", toggleMode);
    $("bios-read").addEventListener("click", readSettings);
    $("bios-preview").addEventListener("click", preview);
    $("bios-propose").addEventListener("click", propose);
    $("bios-record-save").addEventListener("click", saveRecord);
    $("bios-server").addEventListener("change", serverChanged);
    $("bios-profile").addEventListener("change", profileChanged);
    await load();
  });
})(typeof window !== "undefined" ? window : globalThis);
