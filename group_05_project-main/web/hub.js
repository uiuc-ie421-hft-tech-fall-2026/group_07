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

  function describeEvent(event) {
    switch (event.type) {
      case "user": return { cls: "chat-msg chat-user", text: event.text };
      case "assistant": return { cls: "chat-msg chat-assistant", text: event.text };
      case "tool": {
        const args = event.arguments ? JSON.stringify(event.arguments) : "";
        return { cls: "chat-tool" + (event.ok ? "" : " chat-error"),
          text: (event.ok ? "✓ " : "✗ ") + event.name + "(" + args + ")" + (event.summary ? " → " + event.summary : ""),
          image: event.images && event.images[0] };
      }
      case "approval": return { cls: "chat-tool hub-warn", text: "Waiting for approval: " + event.title };
      case "approved": return { cls: "chat-tool hub-ok", text: event.user + " approved " + event.name };
      case "declined": return { cls: "chat-tool hub-warn", text: event.user + " declined " + event.name };
      case "error": return { cls: "chat-msg chat-error", text: event.text };
      default: return { cls: "chat-tool", text: JSON.stringify(event) };
    }
  }

  // Which fields each provider needs, and what "Automatic" means for its two models.
  function memoryLine(note) {
    return (note.server ? note.server + ": " : "") + note.note + "  (" + (note.by || "?") + ", " +
      String(note.time || "").slice(0, 10) + ")";
  }

  function conversationLabel(conversation) {
    const tag = { watch: "[check] ", summary: "[summary] " }[conversation.started_as || conversation.kind] || "";
    return tag + (conversation.title || conversation.id);
  }

  // Under a finished health check or summary run: replying turns it into a chat that keeps its findings.
  function runReplyNote(conversation) {
    return "Reply below to ask about this " + (conversation.kind === "summary" ? "summary" : "check") +
      ": the chat model takes over with the agent's normal access and this " +
      (conversation.kind === "summary" ? "summary's" : "check's") + " findings.";
  }

  function providerHints(provider) {
    if (provider === "anthropic") {
      return { base: false, key: true, effort: true, models: true, keyPlaceholder: "sk-ant-…",
        autoChat: "claude-opus-5-5", autoWatch: "same as chat" };
    }
    if (provider === "openai") {
      return { base: false, key: true, effort: true, models: true, keyPlaceholder: "sk-…",
        autoChat: "the listed Sol model", autoWatch: "the listed Luna model" };
    }
    if (provider === "local") {
      return { base: true, key: true, effort: false, models: true, keyPlaceholder: "only if the API needs one",
        autoChat: "first listed model", autoWatch: "same as chat" };
    }
    return { base: false, key: false, effort: false, models: false, keyPlaceholder: "", autoChat: "", autoWatch: "" };
  }

  const OTHER_MODEL = "__other__";

  // Options for a model <select>: Automatic, the listed models (plus a saved one the list lacks), Other.
  function modelOptions(models, saved, autoLabel) {
    const names = (models || []).slice();
    if (saved && !names.includes(saved)) names.unshift(saved);
    return [{ value: "", label: "Automatic" + (autoLabel ? " (" + autoLabel + ")" : "") },
      ...names.map((name) => ({ value: name, label: name })),
      { value: OTHER_MODEL, label: "Other… (type a model name)" }];
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { memoryLine, conversationLabel, runReplyNote, snippetFor, describeEvent, providerHints, modelOptions, OTHER_MODEL };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  // ---- page -----------------------------------------------------------------------------

  const state = { connect: null, os: "windows", token: null, agent: null, conversation: null, poll: null };
  const $ = (id) => document.getElementById(id);

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    if (response.status === 401) {
      location.href = "/login.html?next=" + encodeURIComponent("/hub.html");
      throw new Error("signed out");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || "HTTP " + response.status);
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

  function applyProviderHints() {
    const hints = providerHints($("agent-provider").value);
    $("agent-base-field").hidden = !hints.base;
    $("agent-key-field").hidden = !hints.key;
    $("agent-effort-field").hidden = !hints.effort;
    ["agent-models-row", "agent-model-field", "agent-watch-model-field"].forEach((id) => { $(id).hidden = !hints.models; });
    const config = (state.agent && state.agent.config) || {};
    const sameProvider = config.PROVIDER === $("agent-provider").value;
    $("agent-key").placeholder = sameProvider && config.API_KEY_SET ?
      "saved (" + (config.API_KEY_HINT || "set") + "); leave empty to keep" : hints.keyPlaceholder;
    $("agent-sdk-note").hidden = !($("agent-provider").value === "anthropic" && state.agent && !state.agent.sdk_available);
  }

  // A model field is a <select> of listed models with an "Other…" choice that shows a text box.
  function fillModel(prefix, models, saved, autoLabel) {
    const select = $(prefix + "-select");
    const input = $(prefix);
    select.textContent = "";
    modelOptions(models, saved, autoLabel).forEach((option) =>
      select.appendChild(el("option", { value: option.value }, option.label)));
    select.value = saved || "";
    input.value = saved || "";
    input.hidden = true;
  }

  function modelValue(prefix) {
    const select = $(prefix + "-select");
    return select.value === OTHER_MODEL ? $(prefix).value.trim() : select.value;
  }

  function onModelSelect(prefix) {
    const other = $(prefix + "-select").value === OTHER_MODEL;
    $(prefix).hidden = !other;
    if (other) $(prefix).focus();
  }

  function fillModels(models, suggested) {
    const hints = providerHints($("agent-provider").value);
    const config = (state.agent && state.agent.config) || {};
    const sameProvider = config.PROVIDER === $("agent-provider").value;
    // Keep what is picked now; with nothing picked, preselect the suggestion so Save stores it.
    const chat = modelValue("agent-model") || (sameProvider ? config.MODEL : "") || (suggested && suggested.chat) || "";
    const watch = modelValue("agent-watch-model") || (sameProvider ? config.WATCH_MODEL : "") ||
      (suggested && suggested.watch) || "";
    fillModel("agent-model", models, chat, hints.autoChat);
    fillModel("agent-watch-model", models, watch, hints.autoWatch);
  }

  async function loadModels(quiet) {
    const provider = $("agent-provider").value;
    if (!providerHints(provider).models) return;
    const note = $("agent-models-note");
    note.textContent = "Loading models…";
    try {
      const result = await api("agent/models", { method: "POST", body: JSON.stringify({
        PROVIDER: provider, BASE_URL: $("agent-base").value.trim(), API_KEY: $("agent-key").value }) });
      if ($("agent-provider").value !== provider) return;  // changed while loading
      fillModels(result.models, result.suggested);
      note.textContent = result.models.length + " models listed";
    } catch (error) {
      note.textContent = "Could not list models: " + (error.message || error) +
        (quiet ? "" : ". You can still pick Other and type a model name.");
    }
  }

  function providerChanged() {
    applyProviderHints();
    const config = (state.agent && state.agent.config) || {};
    const provider = $("agent-provider").value;
    const hints = providerHints(provider);
    const same = config.PROVIDER === provider;  // back to the saved provider: show its saved models
    fillModel("agent-model", [], same ? config.MODEL : "", hints.autoChat);
    fillModel("agent-watch-model", [], same ? config.WATCH_MODEL : "", hints.autoWatch);
    $("agent-models-note").textContent = "";
    // List models straight away when nothing more needs typing.
    if (provider === "anthropic" || provider === "openai" ? config.PROVIDER === provider && config.API_KEY_SET :
      provider === "local" && $("agent-base").value.trim()) {
      loadModels(true);
    }
  }

  async function loadAgent() {
    state.agent = await api("agent");
    const config = state.agent.config;
    const effort = $("agent-effort");
    if (!effort.options.length) {
      state.agent.efforts.forEach((value) => effort.appendChild(el("option", { value }, value)));
    }
    $("agent-provider").value = config.PROVIDER;
    $("agent-base").value = config.BASE_URL;
    const hints = providerHints(config.PROVIDER);
    fillModel("agent-model", [], config.MODEL, hints.autoChat);
    fillModel("agent-watch-model", [], config.WATCH_MODEL, hints.autoWatch);
    $("agent-access").value = config.ACCESS;
    $("agent-confirm").value = config.CONFIRM;
    effort.value = config.EFFORT || EFFORT_DEFAULT;
    $("agent-watch").value = config.WATCH_INTERVAL_MIN;
    $("agent-summary-auto").checked = config.SUMMARY_AUTO !== "0";
    $("agent-key").value = "";
    const admin = state.agent.role === "admin";
    $("agent-form").querySelectorAll("input, select, button").forEach((node) => {
      if (node.id !== "agent-watch-now") node.disabled = !admin;
    });
    applyProviderHints();
    renderAlerts();
    renderMemory();
    renderConversationList();
    if (admin && config.PROVIDER !== "off") loadModels(true);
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
    state.conversation = conversation || await api("agent/conversations/" + id);
    renderConversationList();
    renderConversation();
    pollConversation();
    $("chat-log").scrollIntoView({ block: "nearest" });
  }

  async function saveAgent(event) {
    event.preventDefault();
    showError(null);
    const body = {
      PROVIDER: $("agent-provider").value, BASE_URL: $("agent-base").value.trim(),
      MODEL: modelValue("agent-model"), WATCH_MODEL: modelValue("agent-watch-model"),
      ACCESS: $("agent-access").value, CONFIRM: $("agent-confirm").value, EFFORT: $("agent-effort").value,
      WATCH_INTERVAL_MIN: $("agent-watch").value || "0", API_KEY: $("agent-key").value,
      SUMMARY_AUTO: $("agent-summary-auto").checked ? "1" : "0",
    };
    try {
      await api("agent", { method: "PUT", body: JSON.stringify(body) });
      $("agent-status").textContent = "Saved.";
      await loadAgent();
    } catch (error) {
      showError(error);
    }
  }

  async function testAgent() {
    $("agent-status").textContent = "Testing…";
    try {
      const result = await api("agent/test", { method: "POST" });
      $("agent-status").textContent = "Connected. Chat and summary: " + (result.model || "?") +
        "; health checks: " + (result.watch_model || "?") +
        (result.models.length ? " (" + result.models.length + " models listed)" : "");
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
      box.appendChild(el("strong", {}, "The agent wants to: " + conversation.awaiting.title));
      box.appendChild(el("pre", { class: "hub-mono" }, JSON.stringify(conversation.awaiting.arguments, null, 1)));
      const row = el("div", { class: "hub-row" });
      const yes = el("button", { class: "btn btn-primary", type: "button" }, "Approve");
      const no = el("button", { class: "btn", type: "button" }, "Decline");
      yes.addEventListener("click", () => decide(true));
      no.addEventListener("click", () => decide(false));
      row.appendChild(yes);
      row.appendChild(no);
      box.appendChild(row);
      log.appendChild(box);
    }
    if (conversation.busy) log.appendChild(el("div", { class: "hub-note" }, "Working…"));
    else if (conversation.kind !== "chat") log.appendChild(el("div", { class: "hub-note" }, runReplyNote(conversation)));
    log.scrollTop = log.scrollHeight;
  }

  function pollConversation() {
    clearTimeout(state.poll);
    if (!state.conversation || !state.conversation.busy) return;
    state.poll = setTimeout(async () => {
      try {
        state.conversation = await api("agent/conversations/" + state.conversation.id);
        renderConversation();
        if (!state.conversation.busy) loadAgent().catch(() => {});
      } catch (error) {
        showError(error);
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

  async function decide(approve) {
    try {
      state.conversation = await api("agent/decide", { method: "POST", body: JSON.stringify({
        conversation: state.conversation.id, approve }) });
      renderConversation();
      pollConversation();
    } catch (error) {
      showError(error);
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

  // Wiring ------------------------------------------------------------------------------------

  document.addEventListener("DOMContentLoaded", () => {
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
    $("agent-provider").addEventListener("change", providerChanged);
    $("agent-load-models").addEventListener("click", () => loadModels(false));
    $("agent-key").addEventListener("change", () => { if ($("agent-key").value.trim()) loadModels(false); });
    $("agent-base").addEventListener("change", () => { if ($("agent-provider").value === "local") loadModels(false); });
    ["agent-model", "agent-watch-model"].forEach((prefix) =>
      $(prefix + "-select").addEventListener("change", () => onModelSelect(prefix)));
    $("agent-form").addEventListener("submit", saveAgent);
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
      state.conversation = null;
      renderConversation();
      renderConversationList();
    });
    $("chat-conversation").addEventListener("change", async (event) => {
      const id = event.target.value;
      state.conversation = id ? await api("agent/conversations/" + id).catch(showError) : null;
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
      state.conversation = await api("agent/conversations/" + id).catch(showError) || null;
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
