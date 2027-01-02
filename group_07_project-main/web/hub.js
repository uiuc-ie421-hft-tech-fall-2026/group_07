// Hub page: connect PCs, issue agent tokens, run the hosted agent, show the hub's network.
// Talks to kvm-hub under /hub/api (proxied by Caddy behind the console sign-in).
(function (root) {
  "use strict";

  const EFFORT_DEFAULT = "medium";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function snippetFor(snippets, os, token) {
    const text = (snippets && snippets[os]) || "";
    return token ? text.split("<TOKEN>").join(token) : text;
  }

  // Bidi overrides, zero-width and other invisible format characters in attacker-influenced text
  // (tool output, model replies, approval titles) can reshape or hide what a chat line or approval
  // card actually says: show the replacement character instead. Display-only — the digest a
  // decision binds to is computed server-side and never passes through this.
  function sanitizeDisplay(value) {
    return String(value).replace(/[\u200B-\u200F\u202A-\u202E\u2066-\u2069\uFEFF]/g, "\uFFFD");
  }

  // The approval card's arguments preview: pretty-printed, display-safe, and bounded so a huge or
  // hostile payload cannot flood the card (event_review.js bounds SEL strings the same way).
  const ARGUMENTS_DISPLAY_LIMIT = 2048;
  function approvalArguments(args) {
    const text = sanitizeDisplay(JSON.stringify(args, null, 1));
    return text.length <= ARGUMENTS_DISPLAY_LIMIT ? text :
      text.slice(0, ARGUMENTS_DISPLAY_LIMIT) + "\n… (truncated)";
  }

  function describeEvent(event) {
    switch (event.type) {
      case "user": return { cls: "chat-msg chat-user", text: sanitizeDisplay(event.text) };
      case "assistant": return { cls: "chat-msg chat-assistant", text: sanitizeDisplay(event.text) };
      case "tool": {
        const args = event.arguments ? JSON.stringify(event.arguments) : "";
        return { cls: "chat-tool" + (event.ok ? "" : " chat-error"),
          text: sanitizeDisplay((event.ok ? "✓ " : "✗ ") + event.name + "(" + args + ")" +
            (event.summary ? " → " + event.summary : "")),
          image: event.images && event.images[0] };
      }
      case "approval": return { cls: "chat-tool hub-warn", text: "Waiting for approval: " + sanitizeDisplay(event.title) };
      case "approved": return { cls: "chat-tool hub-ok",
        text: sanitizeDisplay(event.user + " approved " + event.name) };
      case "declined": return { cls: "chat-tool hub-warn",
        text: sanitizeDisplay(event.user + " declined " + event.name) };
      case "error": return { cls: "chat-msg chat-error", text: sanitizeDisplay(event.text) };
      default: return { cls: "chat-tool", text: sanitizeDisplay(JSON.stringify(event)) };
    }
  }

  // Which fields each provider needs, and what "Automatic" means for its two models.
  function memoryLine(note) {
    return (note.server ? note.server + ": " : "") + note.note + "  (" + (note.by || "?") + ", " +
      String(note.time || "").slice(0, 10) + ")";
  }

  function conversationLabel(conversation) {
    const tag = { watch: "[check] ", summary: "[summary] ", recovery: "[recovery] ",
      bios: "[BIOS] ", routine: "[routine] ", thermal: "[fans] ", experiment: "[experiment] "}[
      conversation.started_as || conversation.kind] || "";
    return tag + (conversation.title || conversation.id);
  }

  // Under a finished health check or summary run: replying turns it into a chat that keeps its findings.
  function runReplyNote(conversation) {
    const noun = { summary: "summary", recovery: "recovery", bios: "BIOS plan",
      routine: "routine proposal", thermal: "fan tuning plan", experiment: "experiment step proposal"}[conversation.kind] || "check";
    return "Reply below to ask about this " + noun +
      ": the chat model takes over with the agent's normal access and this " + noun + "'s findings.";
  }

  const PROVIDERS = ["anthropic", "openai", "local"];
  const PROVIDER_LABELS = { anthropic: "Claude", openai: "OpenAI", local: "OpenAI-compatible API" };
  const OTHER_MODEL = "__other__";

  // What "Automatic" picks, per provider and role (the hub decides; see agent.py MODEL_HINTS).
  function autoLabel(provider, role, chatProvider) {
    if (provider === "openai") return role === "watch" ? "newest Luna" : "newest Sol";
    if (role === "watch" && provider === chatProvider) return "same as chat";
    return provider === "anthropic" ? "claude-opus-5-5" : "first listed";
  }

  // The model <select>: one group per provider that has a key, each starting with Automatic. Without
  // showOlder only the newest model of each tier is offered; a saved model is always kept.
  function modelGroups(catalog, showOlder, saved, role, chatProvider) {
    const active = Object.keys((catalog && catalog.active) || {});
    const groups = [];
    PROVIDERS.filter((provider) => active.includes(provider) || (saved && saved.provider === provider))
      .forEach((provider) => {
        const options = [{ value: provider + "|", label: "Automatic (" + autoLabel(provider, role, chatProvider) + ")" }];
        const seen = new Set();
        ((catalog && catalog.models) || []).forEach((model) => {
          if (model.provider !== provider || seen.has(model.id)) return;
          if (!showOlder && !model.latest) return;
          seen.add(model.id);
          options.push({ value: provider + "|" + model.id, label: model.id });
        });
        if (saved && saved.provider === provider && saved.model && !seen.has(saved.model)) {
          options.splice(1, 0, { value: provider + "|" + saved.model, label: saved.model });
        }
        groups.push({ label: PROVIDER_LABELS[provider], options });
      });
    return groups;
  }

  function parseChoice(value) {
    const at = String(value || "").indexOf("|");
    return at < 0 ? { provider: "", model: "" } : { provider: value.slice(0, at), model: value.slice(at + 1) };
  }

  // Keys a model may use: its provider's active key (the default) or another key of that provider.
  function keyOptions(keys, provider) {
    return [{ value: "", label: "Key: " + PROVIDER_LABELS[provider] + "'s active key" }].concat(
      (keys || []).filter((key) => key.provider === provider)
        .map((key) => ({ value: key.id, label: "Key: " + key.label + (key.hint ? " (" + key.hint + ")" : "") })));
  }

  // Screen reading (screen_read.py, docs/SCREEN-READING.md): its own provider, vision model, saved key and
  // cost bounds, saved with the agent's settings. The provider that reads screens is SCREEN_PROVIDER, else
  // the chat model's, so nothing while the chat agent is off (agent.py role_values).
  function screenProvider(setting, chatProvider) {
    return setting || chatProvider || "off";
  }

  // What an empty model box means for that provider.
  function screenModelPlaceholder(provider, chatProvider) {
    if (provider === "off") return "no model";
    if (provider === "openai") return "automatic (newest Luna)";
    if (provider === "anthropic") {
      return chatProvider === "anthropic" ? "automatic (the chat model)" : "automatic (claude-opus-5-5)";
    }
    return "a vision model it serves, e.g. qwen2.5vl:7b";
  }

  // Said before saving: what will not read screens as set.
  function screenWarning(provider, model) {
    if (provider === "local" && !String(model || "").trim()) {
      return "A local endpoint reads screens only when you name its vision model; until then only blank screens are recognised.";
    }
    return "";
  }

  // From GET /hub/api/screen's settings: what reads screens now, and the model calls used.
  function screenUsageLine(settings) {
    if (!settings) return "";
    const used = (settings.model_calls_last_hour || 0) + " of " + settings.max_per_hour +
      " model reads used in the last hour";
    if (settings.provider === "off") return "No screen model: only blank screens are recognised. " + used + ".";
    const provider = PROVIDER_LABELS[settings.provider] || settings.provider;
    if (!settings.vision) return "The " + provider + " model cannot read images: name a vision model. " + used + ".";
    return "Screens are read by " + (settings.model || "?") + " (" + provider + "). " + used + ".";
  }

  // The PUT body's screen settings from the form's values (empty numbers go back to the defaults).
  function screenBody(fields) {
    const number = (value, fallback) => (String(value == null ? "" : value).trim() || fallback);
    return {
      SCREEN_PROVIDER: fields.provider || "",
      SCREEN_MODEL: String(fields.model || "").trim(),
      SCREEN_KEY: fields.provider === "off" ? "" : fields.key || "",
      SCREEN_MAX_PER_HOUR: number(fields.maxPerHour, "30"),
      SCREEN_MIN_INTERVAL_S: number(fields.minInterval, "20"),
    };
  }

  // A conversation waiting for approval: who may approve it here. The hub decides (agent.py decide);
  // this only keeps buttons a person cannot use out of their way.
  const ROLE_LEVEL = { viewer: "read", operator: "control", admin: "full" };
  const LEVELS = ["read", "control", "full"];
  function approvalView(awaiting, role) {
    if (role !== "operator" && role !== "admin") {
      return { approve: false, decline: false, note: "An operator or admin decides this." };
    }
    const needed = awaiting.name === "change_hub_settings" ? "full" : awaiting.level || "full";
    if (LEVELS.indexOf(needed) > LEVELS.indexOf(ROLE_LEVEL[role])) {
      return { approve: false, decline: true, note: "Only an admin can approve this; you can decline it." };
    }
    return { approve: true, decline: true, note: "" };
  }

  // The body of a decision on one approval card: it names the proposal the person saw (its id and
  // digest), so a stale tab or a repeated click can never decide a later card (agent.py decide).
  function decisionBody(conversationId, awaiting, approve) {
    return { conversation: conversationId, proposal: awaiting.id, digest: awaiting.digest, approve: approve === true };
  }

  // "In effect now" on the Hub page: what the agent may do in each scope, from the hub (agent.py
  // effective_scopes).
  function scopeLines(scopes) {
    return (scopes || []).map((scope) => scope.title + ": " + (scope.lines || []).join(" "));
  }

  function grantSummary(row) {
    if (!row.revision) return "No saved preview.";
    const labels = { read_sensors: "Sensors", collect_inventory: "Inventory" };
    const decisions = Object.entries(row.decisions).map(([task, reason]) =>
      labels[task] + " — " + (reason === "propose" ? "eligible" : reason.replaceAll("_", " ")));
    return [row.paused ? "Paused" : "Expires " + new Date(row.expires_at * 1000).toLocaleString(),
      ...decisions].join(" · ");
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { grantSummary, memoryLine, conversationLabel, runReplyNote, snippetFor, describeEvent, modelGroups, parseChoice,
      keyOptions, autoLabel, OTHER_MODEL, screenProvider, screenModelPlaceholder, screenWarning, screenUsageLine,
      screenBody, approvalView, decisionBody, scopeLines, sanitizeDisplay, approvalArguments, ARGUMENTS_DISPLAY_LIMIT };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  // ---- page -----------------------------------------------------------------------------

  const state = { connect: null, os: "windows", token: null, agent: null, catalog: null, conversation: null, poll: null,
    pollGen: 0, screen: null, screenKey: "",
    // The settings form: `base` is what it was loaded from (a save names its REVISION), `edits` counts the
    // person's changes and `saved` how many of them are saved or discarded. `keyChanges` are the settings
    // this page's own key additions and removals made since `base`.
    base: null, edits: 0, saved: 0, saving: false, keyChanges: [] };
  const formDirty = () => state.base !== null && state.edits !== state.saved;
  const $ = (id) => document.getElementById(id);

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    if (response.status === 401) {
      location.href = "/login.html?next=" + encodeURIComponent("/hub.html");
      throw new Error("signed out");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function showError(error) {
    const box = $("hub-error");
    box.textContent = error ? String(error.message || error) : "";
    box.hidden = !error;
  }

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (key === "class") node.className = value; else node.setAttribute(key, value);
    });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Connect --------------------------------------------------------------------------------

  function renderSetup() {
    if (!state.connect) return;
    const host = $("connect-host").value || state.connect.primary;
    const snippets = state.token && state.token.host === host ? state.token.snippets :
      rewriteHost(state.connect.snippets, state.connect.primary, host);
    $("setup-snippet").textContent = snippetFor(snippets, state.os, state.token && state.token.value);
    $("mcp-url").textContent = "https://" + host + "/mcp";
  }

  function rewriteHost(snippets, from, to) {
    const out = {};
    Object.keys(snippets).forEach((key) => { out[key] = snippets[key].split(from).join(to); });
    return out;
  }

  async function loadConnect() {
    state.connect = await api("connect");
    const select = $("connect-host");
    select.textContent = "";
    state.connect.hosts.forEach((host) => select.appendChild(el("option", { value: host }, host)));
    const ca = state.connect.ca || {};
    $("ca-fingerprint").textContent = ca.available ? "Certificate SHA-256: " + ca.sha256 :
      "The hub has no certificate authority yet (Caddy creates it on first start).";
    $("ca-download").hidden = !ca.available;
    renderSetup();
  }

  // Tokens ----------------------------------------------------------------------------------

  async function loadTokens() {
    const body = $("token-table").querySelector("tbody");
    body.textContent = "";
    let data;
    try {
      data = await api("tokens");
    } catch (error) {
      $("token-admin-note").hidden = false;
      $("token-form").hidden = true;
      return;
    }
    data.tokens.forEach((token) => {
      const row = el("tr");
      row.appendChild(el("td", { class: "hub-mono" }, token.name));
      row.appendChild(el("td", {}, token.access));
      row.appendChild(el("td", {}, token.created ? new Date(token.created * 1000).toLocaleDateString() : ""));
      const cell = el("td");
      const revoke = el("button", { class: "btn btn-danger", type: "button" }, "Revoke");
      revoke.addEventListener("click", async () => {
        if (!confirm("Revoke token " + token.name + "? Agents using it lose access immediately.")) return;
        await api("tokens/" + encodeURIComponent(token.name), { method: "DELETE" }).catch(showError);
        loadTokens();
      });
      cell.appendChild(revoke);
      row.appendChild(cell);
      body.appendChild(row);
    });
    if (!data.tokens.length) {
      const row = el("tr");
      row.appendChild(el("td", { colspan: "4", class: "hub-note" }, "No tokens yet."));
      body.appendChild(row);
    }
  }

  async function createToken(event) {
    event.preventDefault();
    showError(null);
    const host = $("connect-host").value;
    try {
      const data = await api("tokens", { method: "POST", body: JSON.stringify({
        name: $("token-name").value.trim(), access: $("token-access").value, host }) });
      state.token = { value: data.token, snippets: data.snippets, host };
      $("token-value").textContent = data.token;
      $("token-new").hidden = false;
      renderSetup();
      loadTokens();
    } catch (error) {
      showError(error);
    }
  }

  // Hosted agent ------------------------------------------------------------------------------

  // `chosen`: the unsaved choice of active keys to keep, as activeKeyChoices() gives it.
  function renderKeys(chosen) {
    const config = state.agent.config;
    const keys = config.keys || [];
    const box = $("agent-keys");
    box.textContent = "";
    if (!keys.length) {
      box.textContent = "No keys saved yet. Add one below; it is checked by listing its models.";
      return;
    }
    const admin = state.agent.role === "admin";
    PROVIDERS.forEach((provider) => {
      const own = keys.filter((key) => key.provider === provider);
      if (!own.length) return;
      const setting = "KEY_" + provider.toUpperCase();
      const active = chosen && own.some((key) => key.id === chosen[setting]) ? chosen[setting] :
        config[setting] || own[0].id;
      box.appendChild(el("strong", {}, PROVIDER_LABELS[provider]));
      own.forEach((key) => {
        const row = el("div", { class: "hub-row" });
        const radio = el("input", { type: "radio", name: "active-" + provider, value: key.id });
        radio.checked = key.id === active;
        radio.disabled = !admin;
        radio.dataset.provider = provider;
        const label = el("label", { class: "hub-check" });
        label.appendChild(radio);
        label.appendChild(document.createTextNode(" " + key.label + "  " + (key.base_url ? key.base_url + " " : "") +
          (key.hint ? key.hint : "") + (key.created ? "  added " + key.created : "")));
        row.appendChild(label);
        const remove = el("button", { class: "btn btn-sm", type: "button" }, "Delete");
        remove.disabled = !admin;
        remove.addEventListener("click", () => removeKey(key).catch(showError));
        row.appendChild(remove);
        box.appendChild(row);
      });
    });
    box.appendChild(el("div", { class: "hub-note" },
      "The selected key of each provider is used for its models unless a model picks another below."));
  }

  function activeKeyChoices() {
    const chosen = {};
    document.querySelectorAll("#agent-keys input[type=radio]:checked").forEach((radio) => {
      chosen["KEY_" + radio.dataset.provider.toUpperCase()] = radio.value;
    });
    return chosen;
  }

  async function addKey() {
    showError(null);
    const provider = $("key-provider").value;
    const note = $("agent-keys-note");
    note.textContent = "Checking the key…";
    try {
      const result = await api("agent/keys", { method: "POST", body: JSON.stringify({
        provider, label: $("key-label").value, base_url: $("key-base").value.trim(), secret: $("key-secret").value }) });
      $("key-secret").value = "";
      $("key-label").value = "";
      state.keyChanges.push((settings) => {
        const setting = "KEY_" + provider.toUpperCase();
        settings[setting] = settings[setting] || result.key.id;
      });
      note.textContent = "Added " + result.key.label + " (" + result.models + " models listed).";
      await loadAgent();
    } catch (error) {
      note.textContent = "";
      showError(error);
    }
  }

  async function removeKey(key) {
    if (!confirm("Delete the key " + key.label + "? Models that use it stop working until another key is picked.")) return;
    await api("agent/keys/" + key.id, { method: "DELETE" });
    state.keyChanges.push((settings) => {
      ["KEY_ANTHROPIC", "KEY_OPENAI", "KEY_LOCAL", "CHAT_KEY", "WATCH_KEY", "SCREEN_KEY"].forEach((setting) => {
        if (settings[setting] === key.id) settings[setting] = "";
      });
    });
    $("agent-keys-note").textContent = "Deleted " + key.label + ".";
    await loadAgent();
  }

  function keyProviderChanged() {
    const local = $("key-provider").value === "local";
    $("key-base").hidden = !local;
    $("key-secret").placeholder = local ? "API key (only if it needs one)" : "API key";
  }

  // A model field: grouped <select>, an Other… choice that shows a provider and a name box, and a key.
  function fillModelField(prefix, role, saved) {
    const select = $(prefix + "-select");
    const chat = role === "watch" ? parseChoice($("agent-model-select").value).provider || saved.provider : saved.provider;
    select.textContent = "";
    const groups = modelGroups(state.catalog, $("agent-show-older").checked, saved, role, chat);
    if (!groups.length) select.appendChild(el("option", { value: "" }, "Add an API key first"));
    groups.forEach((group) => {
      const node = el("optgroup", { label: group.label });
      group.options.forEach((option) => node.appendChild(el("option", { value: option.value }, option.label)));
      select.appendChild(node);
    });
    if (groups.length) select.appendChild(el("option", { value: OTHER_MODEL }, "Other… (type a model name)"));
    const wanted = saved.provider ? saved.provider + "|" + (saved.model || "") : "";
    select.value = wanted;
    if (select.value !== wanted && groups.length) select.value = groups[0].options[0].value;
    const providerSelect = $(prefix + "-provider");
    providerSelect.textContent = "";
    groups.forEach((group) => {
      const provider = parseChoice(group.options[0].value).provider;
      providerSelect.appendChild(el("option", { value: provider }, group.label));
    });
    $(prefix + "-other").hidden = true;
    fillKeyField(prefix, saved.key);
  }

  function fillKeyField(prefix, savedKey) {
    const choice = modelChoice(prefix);
    const select = $(prefix + "-key");
    select.textContent = "";
    const options = choice.provider ? keyOptions(state.agent.config.keys, choice.provider) : [];
    options.forEach((option) => select.appendChild(el("option", { value: option.value }, option.label)));
    select.value = options.some((option) => option.value === savedKey) ? savedKey : "";
    select.hidden = options.length < 3;  // only worth showing when the provider has two or more keys
  }

  function modelChoice(prefix) {
    const value = $(prefix + "-select").value;
    if (value === OTHER_MODEL) return { provider: $(prefix + "-provider").value, model: $(prefix).value.trim() };
    return parseChoice(value);
  }

  function onModelSelect(prefix) {
    const other = $(prefix + "-select").value === OTHER_MODEL;
    $(prefix + "-other").hidden = !other;
    if (other) $(prefix).focus();
    fillKeyField(prefix, $(prefix + "-key").value);
    applyEffort();
    if (prefix === "agent-model") fillScreenChoices(state.screenKey);
  }

  function applyEffort() {
    const providers = [modelChoice("agent-model").provider, modelChoice("agent-watch-model").provider];
    $("agent-effort-field").hidden = !providers.some((p) => p === "anthropic" || p === "openai");
    $("agent-sdk-note").hidden = !(providers.includes("anthropic") && state.agent && !state.agent.sdk_available);
  }

  function savedChoices() {
    const config = state.agent.config;
    const chatProvider = config.PROVIDER !== "off" ? config.PROVIDER : "";
    return {
      chat: { provider: chatProvider, model: chatProvider ? config.MODEL : "", key: config.CHAT_KEY },
      watch: { provider: config.WATCH_PROVIDER || chatProvider, model: config.WATCH_MODEL, key: config.WATCH_KEY },
    };
  }

  // With unsaved edits the form's own choices are refilled, not the saved ones: new keys and models
  // appear in the lists without undoing what the person picked or is typing.
  function fillModelFields() {
    const saved = savedChoices();
    const typed = {};
    if (formDirty()) {
      [["agent-model", "chat"], ["agent-watch-model", "watch"]].forEach(([prefix, role]) => {
        typed[prefix] = $(prefix + "-select").value === OTHER_MODEL;
        saved[role] = Object.assign(modelChoice(prefix), { key: $(prefix + "-key").value });
      });
    }
    fillModelField("agent-model", "chat", saved.chat);
    fillModelField("agent-watch-model", "watch", saved.watch);
    Object.entries(typed).forEach(([prefix, other]) => {
      if (!other) return;
      const role = prefix === "agent-model" ? "chat" : "watch";
      $(prefix + "-select").value = OTHER_MODEL;
      $(prefix + "-provider").value = saved[role].provider;
      $(prefix + "-other").hidden = false;
      fillKeyField(prefix, saved[role].key);
    });
    applyEffort();
    fillScreenChoices(state.screenKey);
  }

  // Screen reading ---------------------------------------------------------------------------

  function chatProviderNow() {
    return $("agent-enabled").checked ? modelChoice("agent-model").provider : "";
  }

  function fillScreenFields() {
    const config = state.agent.config;
    $("screen-provider").value = config.SCREEN_PROVIDER || "";
    $("screen-model").value = config.SCREEN_MODEL || "";
    $("screen-max-per-hour").value = config.SCREEN_MAX_PER_HOUR;
    $("screen-min-interval").value = config.SCREEN_MIN_INTERVAL_S;
    state.screenKey = config.SCREEN_KEY || "";
    fillScreenChoices(state.screenKey);
  }

  // The model suggestions and key list follow the provider that would read screens.
  function fillScreenChoices(savedKey) {
    const chat = chatProviderNow();
    const provider = screenProvider($("screen-provider").value, chat);
    $("screen-model").placeholder = screenModelPlaceholder(provider, chat);
    const list = $("screen-model-list");
    list.textContent = "";
    const showOlder = $("agent-show-older").checked;
    ((state.catalog && state.catalog.models) || []).forEach((model) => {
      if (model.provider === provider && model.chat && (showOlder || model.latest)) {
        list.appendChild(el("option", { value: model.id }));
      }
    });
    const select = $("screen-key");
    select.textContent = "";
    const options = PROVIDERS.includes(provider) ? keyOptions(state.agent.config.keys, provider) : [];
    options.forEach((option) => select.appendChild(el("option", { value: option.value }, option.label)));
    select.value = options.some((option) => option.value === savedKey) ? savedKey : "";
    select.hidden = options.length < 3;  // as for the other models: only with two or more keys
    renderScreenNote();
  }

  function renderScreenNote() {
    const provider = screenProvider($("screen-provider").value, chatProviderNow());
    $("screen-usage").textContent = [screenWarning(provider, $("screen-model").value),
      screenUsageLine(state.screen)].filter(Boolean).join(" ");
  }

  async function loadScreenUsage() {
    try {
      state.screen = (await api("screen")).settings || null;
    } catch (error) {
      state.screen = null;
    }
    renderScreenNote();
  }

  function screenFormBody() {
    return screenBody({ provider: $("screen-provider").value, model: $("screen-model").value,
      key: $("screen-key").value, maxPerHour: $("screen-max-per-hour").value,
      minInterval: $("screen-min-interval").value });
  }

  async function loadCatalog() {
    const note = $("agent-keys-note");
    try {
      state.catalog = await api("agent/catalog");
      const errors = Object.entries(state.catalog.errors || {});
      note.textContent = errors.map(([provider, text]) => PROVIDER_LABELS[provider] + ": " + text).join("  ");
    } catch (error) {
      note.textContent = "Could not list models: " + (error.message || error);
    }
    fillModelFields();
  }

  // Whether two copies of the settings hold the same values (the rest is derived from them).
  function sameSettings(a, b) {
    const derived = ["keys", "API_KEY_SET", "API_KEY_HINT", "MODEL_EFFECTIVE", "REVISION"];
    return Object.keys(Object.assign({}, a, b)).every((key) => derived.includes(key) ||
      String(a[key] ?? "") === String(b[key] ?? ""));
  }

  // Reloads the agent's state. The settings form is refilled only while it has no unsaved edits (or
  // `discard` drops them); everything else on the page always refreshes.
  async function loadAgent(options) {
    state.agent = await api("agent");
    const config = state.agent.config;
    if (options && options.discard) state.saved = state.edits;
    const dirty = formDirty();
    const effort = $("agent-effort");
    if (!effort.options.length) {
      state.agent.efforts.forEach((value) => effort.appendChild(el("option", { value }, value)));
    }
    $("agent-show-older").checked = localStorage.getItem("hub.showOlderModels") === "1";
    if (!dirty) {
      state.base = config;
      state.keyChanges = [];
      $("agent-enabled").checked = config.PROVIDER !== "off";
      $("agent-access").value = config.ACCESS;
      $("agent-confirm").value = config.CONFIRM;
      effort.value = config.EFFORT || EFFORT_DEFAULT;
      $("agent-watch").value = config.WATCH_INTERVAL_MIN;
      $("agent-summary-auto").checked = config.SUMMARY_AUTO !== "0";
    } else if (state.keyChanges.length) {
      // Adding or removing a key here changes the saved settings too. Move on to the new REVISION only
      // if that is all that changed; anyone else's change still gets the save refused.
      const expected = Object.assign({}, state.base);
      state.keyChanges.forEach((change) => change(expected));
      if (sameSettings(expected, config)) {
        state.base = config;
        state.keyChanges = [];
      }
    }
    const admin = state.agent.role === "admin";
    const operator = admin || state.agent.role === "operator";
    $("agent-form").querySelectorAll("input, select, button").forEach((node) => {
      if (node.id !== "agent-watch-now") node.disabled = !admin;
    });
    // Running a check, chatting and the memory need an operator (hub.py); viewers only read.
    $("agent-watch-now").hidden = !operator;
    $("chat-form").hidden = !operator;
    $("memory-form").hidden = !operator;
    const scopes = $("agent-scopes");
    scopes.textContent = "";
    scopeLines(state.agent.scopes).forEach((line) => scopes.appendChild(el("div", {}, line)));
    renderKeys(dirty ? activeKeyChoices() : null);
    if (!dirty) fillScreenFields();
    fillModelFields();
    loadScreenUsage();
    renderAlerts();
    renderMemory();
    renderConversationList();
    if (admin && (config.keys || []).length) loadCatalog();
  }

  function renderAlerts() {
    const box = $("agent-alerts");
    box.textContent = "";
    const watch = state.agent.watch || {};
    if (watch.last_result) {
      box.appendChild(withChatLink(el("div", { class: watch.last_result.status === "ok" ? "hub-ok" : "hub-warn" },
        "Last health check " + (watch.last_result.time || "") + ": " + watch.last_result.status),
        watch.last_result.conversation));
    }
    if (!state.agent.alerts.length) {
      box.appendChild(el("div", {}, "No alerts."));
      return;
    }
    state.agent.alerts.slice(0, 10).forEach((alert) => {
      box.appendChild(withChatLink(el("div", { class: alert.status === "alert" ? "hub-bad" : "hub-warn" },
        alert.time + "  " + alert.text), alert.conversation));
    });
  }

  function renderMemory() {
    const box = $("agent-memory");
    box.textContent = "";
    const notes = state.agent.memory || [];
    if (!notes.length) {
      box.textContent = "Nothing remembered yet.";
      return;
    }
    notes.forEach((note) => {
      const row = el("div", { class: "hub-row" }, memoryLine(note));
      const forget = el("button", { class: "btn btn-sm", type: "button" }, "Forget");
      forget.hidden = state.agent.role !== "admin" && state.agent.role !== "operator";
      forget.addEventListener("click", async () => {
        try {
          await api("agent/memory/" + note.id, { method: "DELETE" });
          await loadAgent();
        } catch (error) {
          showError(error);
        }
      });
      row.appendChild(document.createTextNode(" "));
      row.appendChild(forget);
      box.appendChild(row);
    });
  }

  async function addMemory(event) {
    event.preventDefault();
    showError(null);
    try {
      await api("agent/memory", { method: "POST", body: JSON.stringify({
        note: $("memory-note").value, server: $("memory-server").value.trim() }) });
      $("memory-note").value = "";
      await loadAgent();
    } catch (error) {
      showError(error);
    }
  }

  // A "Show in chat" button for a health check that is still in memory (the last 40 conversations).
  function withChatLink(node, id) {
    if (!id || !state.agent.conversations.some((c) => c.id === id)) return node;
    const button = el("button", { class: "btn btn-sm", type: "button" }, "Show in chat");
    button.addEventListener("click", () => openConversation(id).catch(showError));
    node.appendChild(document.createTextNode(" "));
    node.appendChild(button);
    return node;
  }

  async function openConversation(id, conversation) {
    const gen = stopPolling();
    const next = conversation || await api("agent/conversations/" + id);
    if (gen !== state.pollGen) return;  // another conversation was picked meanwhile
    state.conversation = next;
    renderConversationList();
    renderConversation();
    pollConversation();
    $("chat-log").scrollIntoView({ block: "nearest" });
  }

  async function saveAgent(event) {
    event.preventDefault();
    if (state.saving) return;  // a second save would name the same REVISION and be refused
    showError(null);
    const chat = modelChoice("agent-model");
    const watch = modelChoice("agent-watch-model");
    const enabled = $("agent-enabled").checked;
    if (enabled && !chat.provider) {
      showError(new Error("add an API key and pick a chat model first"));
      return;
    }
    const body = Object.assign({
      PROVIDER: enabled ? chat.provider : "off", MODEL: chat.model, CHAT_KEY: $("agent-model-key").value,
      WATCH_PROVIDER: watch.provider && watch.provider !== chat.provider ? watch.provider : "",
      WATCH_MODEL: watch.model, WATCH_KEY: $("agent-watch-model-key").value,
      ACCESS: $("agent-access").value, CONFIRM: $("agent-confirm").value, EFFORT: $("agent-effort").value,
      WATCH_INTERVAL_MIN: $("agent-watch").value || "0",
      SUMMARY_AUTO: $("agent-summary-auto").checked ? "1" : "0",
      // The settings this form was loaded from: a save over someone else's newer change is refused.
      REVISION: (state.base || state.agent.config).REVISION,
    }, activeKeyChoices(), screenFormBody());
    const edits = state.edits;
    state.saving = true;
    try {
      const result = await api("agent", { method: "PUT", body: JSON.stringify(body) });
      // What was sent is saved; anything edited since is still unsaved, on top of this new revision.
      state.saved = edits;
      state.base = result.config || state.base;
      state.keyChanges = [];
      const warning = screenWarning(screenProvider(body.SCREEN_PROVIDER, body.PROVIDER === "off" ? "" : body.PROVIDER),
        body.SCREEN_MODEL);
      $("agent-status").textContent = (state.edits === edits ? "Saved." :
        "Saved, except what you changed while saving: press Save again.") + (warning ? " " + warning : "");
      await loadAgent();
    } catch (error) {
      showError(error);
      if (error.status === 409) {
        await loadAgent({ discard: true }).catch(() => {});
        $("agent-status").textContent = "Not saved: the settings were changed elsewhere. The form now shows them; " +
          "make your change again.";
      }
    } finally {
      state.saving = false;
    }
  }

  async function testAgent() {
    $("agent-status").textContent = "Testing…";
    try {
      const result = await api("agent/test", { method: "POST" });
      $("agent-status").textContent = "Connected. Chat and summary: " + PROVIDER_LABELS[result.provider] + " " +
        (result.model || "?") + "; health checks: " + PROVIDER_LABELS[result.watch_provider] + " " +
        (result.watch_model || "?");
    } catch (error) {
      $("agent-status").textContent = "";
      showError(error);
    }
  }

  // Chat -------------------------------------------------------------------------------------

  function renderConversationList() {
    const select = $("chat-conversation");
    select.textContent = "";
    select.appendChild(el("option", { value: "" }, "New conversation"));
    state.agent.conversations.forEach((conversation) => {
      select.appendChild(el("option", { value: conversation.id }, conversationLabel(conversation)));
    });
    const current = state.conversation;
    if (current && !state.agent.conversations.some((c) => c.id === current.id)) {
      select.appendChild(el("option", { value: current.id }, conversationLabel(current)));
    }
    select.value = current ? current.id : "";
  }

  function renderConversation() {
    const log = $("chat-log");
    log.textContent = "";
    const conversation = state.conversation;
    if (!conversation) return;
    conversation.events.forEach((event) => {
      const view = describeEvent(event);
      const node = el("div", { class: view.cls }, view.text);
      if (view.image) node.appendChild(el("img", { src: view.image, alt: "Screenshot" }));
      log.appendChild(node);
    });
    if (conversation.awaiting) {
      const box = el("div", { class: "chat-approval" });
      box.appendChild(el("strong", {}, "The agent wants to: " + sanitizeDisplay(conversation.awaiting.title)));
      box.appendChild(el("pre", { class: "hub-mono" }, approvalArguments(conversation.awaiting.arguments)));
      const awaiting = conversation.awaiting;
      const view = approvalView(awaiting, state.agent && state.agent.role);
      const row = el("div", { class: "hub-row" });
      if (view.approve) {
        const yes = el("button", { class: "btn btn-primary", type: "button" }, "Approve");
        yes.addEventListener("click", () => decide(conversation.id, awaiting, true));
        row.appendChild(yes);
      }
      if (view.decline) {
        const no = el("button", { class: "btn", type: "button" }, "Decline");
        no.addEventListener("click", () => decide(conversation.id, awaiting, false));
        row.appendChild(no);
      }
      if (view.note) row.appendChild(el("span", { class: "hub-note" }, view.note));
      box.appendChild(row);
      log.appendChild(box);
    }
    if (conversation.busy) log.appendChild(el("div", { class: "hub-note" }, "Working…"));
    else if (conversation.kind !== "chat") log.appendChild(el("div", { class: "hub-note" }, runReplyNote(conversation)));
    log.scrollTop = log.scrollHeight;
  }

  // Stops the chat poll and makes any reply already on its way be ignored, so a slow answer for
  // one conversation can never replace the conversation the operator has since opened or started.
  function stopPolling() {
    clearTimeout(state.poll);
    state.poll = null;
    state.pollGen += 1;
    return state.pollGen;
  }

  function pollConversation() {
    const gen = stopPolling();
    if (!state.conversation || !state.conversation.busy) return;
    const id = state.conversation.id;
    state.poll = setTimeout(async () => {
      try {
        const next = await api("agent/conversations/" + id);
        if (gen !== state.pollGen) return;
        state.conversation = next;
        renderConversation();
        if (!state.conversation.busy) loadAgent().catch(() => {});
      } catch (error) {
        if (gen === state.pollGen) showError(error);
        return;
      }
      pollConversation();
    }, 1200);
  }

  async function sendChat(event) {
    event.preventDefault();
    showError(null);
    const input = $("chat-input");
    const message = input.value.trim();
    if (!message) return;
    try {
      state.conversation = await api("agent/chat", { method: "POST", body: JSON.stringify({
        message, conversation: state.conversation ? state.conversation.id : null }) });
      input.value = "";
      renderConversation();
      pollConversation();
    } catch (error) {
      showError(error);
    }
  }

  // Decides the card that was clicked, never whatever the conversation waits for by now.
  async function decide(conversationId, awaiting, approve) {
    try {
      const next = await api("agent/decide", { method: "POST",
        body: JSON.stringify(decisionBody(conversationId, awaiting, approve)) });
      if (!state.conversation || state.conversation.id !== conversationId) return;  // another one is open now
      state.conversation = next;
      renderConversation();
      pollConversation();
    } catch (error) {
      showError(error);
      // A stale card (decided elsewhere, or replaced): show the conversation as it is now.
      if (error.status === 409 && state.conversation && state.conversation.id === conversationId) {
        await openConversation(conversationId).catch(() => {});
      }
    }
  }

  // Network ----------------------------------------------------------------------------------

  async function loadNetwork() {
    const data = await api("network");
    const summary = $("network-summary");
    summary.textContent = "";
    const add = (label, value) => {
      const box = el("div", { class: "hub-field" });
      box.appendChild(el("span", {}, label));
      box.appendChild(el("strong", { class: "hub-mono" }, value || "-"));
      summary.appendChild(box);
    };
    if (data.error) {
      add("Configuration", data.error);
    } else {
      const vlan = data.management && data.management.vlan;
      add("Mode", data.mode === "dual" ? "two ports (private BMC switch)" :
        vlan ? "one port, BMCs on VLAN " + vlan.id : "one port (shared LAN)");
      add("Uplink", (data.uplink.interface || "?") + " " + (data.uplink.ipv4 || []).join(", "));
      add("Servers / BMCs", (data.management.interface || "?") + " " + (data.management.network || ""));
      add("Hostname", data.hostname ? data.hostname + ".local" : "");
    }
    const warnings = $("network-warnings");
    warnings.textContent = "";
    (data.warnings || []).forEach((text) => warnings.appendChild(el("p", { class: "hub-warn" }, text)));
    const body = $("lease-table").querySelector("tbody");
    body.textContent = "";
    const leases = (data.management && data.management.leases) || [];
    leases.forEach((lease) => {
      const row = el("tr");
      [lease.ip, lease.mac, lease.hostname || ""].forEach((value) => row.appendChild(el("td", { class: "hub-mono" }, value)));
      body.appendChild(row);
    });
    if (!leases.length) {
      const row = el("tr");
      row.appendChild(el("td", { colspan: "3", class: "hub-note" },
        data.mode === "dual" ? "No BMC has asked for an address yet." :
          data.management && data.management.vlan ?
            "BMC VLAN " + data.management.vlan.id + " on " + data.management.vlan.parent +
              ": the hub does not hand out addresses there; use discover_bmcs to find BMCs." :
            "One-port mode: the LAN's router hands out addresses; use discover_bmcs to find BMCs."));
      body.appendChild(row);
    }
  }

  function wireGrants() {
    const panel = $("grant-panel");
    if (!panel) return;
    const target = $("grant-target"), save = $("grant-save"), pause = $("grant-pause");
    const reload = $("grant-reload"), note = $("grant-notice");
    const inputs = { read_sensors: $("grant-sensors"), collect_inventory: $("grant-inventory") };
    let data, row;
    function render() {
      row = data.grants.find(item => item.server === target.value);
      for (const [task, input] of Object.entries(inputs)) input.checked = !!row?.tasks.includes(task);
      save.disabled = !row?.binding || data.role === "viewer" ||
        (data.role !== "admin" && (!row.revision || row.paused));
      pause.disabled = !row?.revision || row.paused || data.role === "viewer";
      save.textContent = data.role === "admin" ? "Save for 30 minutes" : "Save narrower scope";
      $("grant-state").textContent = data.owner + " · " + (row ? grantSummary(row) : "No servers configured.");
    }
    async function update(action) {
      const server = target.value;
      const body = action && { action, server, revision: row.revision };
      if (action === "save") Object.assign(body, { binding: row.binding,
        tasks: Object.keys(inputs).filter(key => inputs[key].checked),
        expires_at: data.role === "admin" ? Math.floor(Date.now() / 1000) + 1800 : row.expires_at });
      target.disabled = save.disabled = pause.disabled = reload.disabled = true;
      note.textContent = "";
      try {
        data = await api("agent/grants", body && { method: "POST", body: JSON.stringify(body) });
        target.replaceChildren(...data.grants.map(item => el("option", { value: item.server }, item.server)));
        if (data.grants.some(item => item.server === server)) target.value = server;
        render();
      } catch (error) {
        data = row = null;
        target.replaceChildren();
        $("grant-state").textContent = "";
        note.textContent = error.message + " Refresh to review current permissions.";
      } finally {
        panel.hidden = false;
        target.disabled = !data || !data.grants.length;
        reload.disabled = false;
      }
    }
    target.onchange = () => { note.textContent = ""; render(); };
    save.onclick = () => update("save");
    pause.onclick = () => update("pause");
    reload.onclick = () => update();
    update();
  }

  // Wiring ------------------------------------------------------------------------------------

  document.addEventListener("DOMContentLoaded", () => {
    wireGrants();
    document.querySelectorAll("[data-os]").forEach((button) => button.addEventListener("click", () => {
      state.os = button.dataset.os;
      document.querySelectorAll("[data-os]").forEach((other) =>
        other.setAttribute("aria-pressed", String(other === button)));
      renderSetup();
    }));
    document.querySelectorAll("[data-copy]").forEach((button) => button.addEventListener("click", async () => {
      const text = $(button.dataset.copy).textContent;
      try {
        await navigator.clipboard.writeText(text);
        button.textContent = "Copied";
        setTimeout(() => { button.textContent = "Copy"; }, 1500);
      } catch (error) {
        showError("Copy failed; select the text instead.");
      }
    }));
    $("connect-host").addEventListener("change", renderSetup);
    $("token-form").addEventListener("submit", createToken);
    $("key-provider").addEventListener("change", keyProviderChanged);
    $("key-add").addEventListener("click", addKey);
    $("agent-show-older").addEventListener("change", () => {
      localStorage.setItem("hub.showOlderModels", $("agent-show-older").checked ? "1" : "0");
      fillModelFields();
    });
    ["agent-model", "agent-watch-model"].forEach((prefix) =>
      $(prefix + "-select").addEventListener("change", () => onModelSelect(prefix)));
    $("agent-model-provider").addEventListener("change", () => onModelSelect("agent-model"));
    $("agent-watch-model-provider").addEventListener("change", () => onModelSelect("agent-watch-model"));
    $("agent-form").addEventListener("submit", saveAgent);
    // The new key's own fields and "Show older models" are not settings that Save sends.
    const unsaved = ["key-provider", "key-label", "key-base", "key-secret", "agent-show-older"];
    ["input", "change"].forEach((name) => $("agent-form").addEventListener(name, (event) => {
      if (!unsaved.includes(event.target.id)) state.edits += 1;
    }));
    $("agent-enabled").addEventListener("change", () => fillScreenChoices(state.screenKey));
    $("screen-provider").addEventListener("change", () => fillScreenChoices(state.screenKey));
    $("screen-key").addEventListener("change", () => { state.screenKey = $("screen-key").value; });
    $("screen-model").addEventListener("input", renderScreenNote);
    $("agent-test").addEventListener("click", testAgent);
    $("agent-watch-now").addEventListener("click", async () => {
      showError(null);
      try {
        const started = await api("agent/watch", { method: "POST" });
        $("agent-status").textContent = "Health check running; it shows in the chat below.";
        await openConversation(started.conversation.id, started.conversation);
      } catch (error) {
        showError(error);
      }
    });
    $("chat-form").addEventListener("submit", sendChat);
    $("memory-form").addEventListener("submit", addMemory);
    $("chat-new").addEventListener("click", () => {
      stopPolling();
      state.conversation = null;
      renderConversation();
      renderConversationList();
    });
    $("chat-conversation").addEventListener("change", async (event) => {
      const id = event.target.value;
      const gen = stopPolling();
      const next = id ? await api("agent/conversations/" + id).catch(showError) : null;
      if (gen !== state.pollGen) return;  // another conversation was picked meanwhile
      state.conversation = next;
      renderConversation();
      pollConversation();
    });
    Promise.all([loadConnect(), loadTokens(), loadAgent(), loadNetwork()]).catch(showError)
      .then(openFromLink);
  });

  // Links from the Servers page: ?ask=<question> fills the chat box; ?conversation=<id> opens one.
  async function openFromLink() {
    const params = new URLSearchParams(location.search);
    const id = params.get("conversation");
    const ask = params.get("ask");
    if (id && /^[0-9a-f]{12}$/.test(id)) {
      const gen = stopPolling();
      const next = await api("agent/conversations/" + id).catch(showError) || null;
      if (gen !== state.pollGen) return;
      state.conversation = next;
      renderConversationList();
      renderConversation();
      pollConversation();
    }
    if (id || ask) $("agent-title").scrollIntoView();
    if (ask) {
      $("chat-input").value = ask;
      $("chat-input").focus();
    }
  }
})(typeof window !== "undefined" ? window : globalThis);
