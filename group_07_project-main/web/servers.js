// Every server on the hub at a glance: the Servers page (servers.html) and the console's
// "All servers" block on the Overview tab. Reads kvm-hub's /hub/api/fleet, which holds the
// latest health snapshot of each server and the hub agent's written summary.
(function (root) {
  "use strict";

  const LABELS = { unreachable: "Unreachable", off: "Powered off", ok: "Healthy",
    unknown: "Not checked yet" };

  // Performance mode (poll.js) stretches the steady-state interval; busy polls stay quick.
  function pollDelay(ms) {
    return typeof root.kvmPoll === "object" && root.kvmPoll ? root.kvmPoll.delay(ms) : ms;
  }

  // ---- pure helpers (exported for tests) --------------------------------------------------

  // An attention item with "critical", "fault" or "non-recoverable" is the critical severity;
  // anything else that needs attention is a warning.
  function criticalAttention(server) {
    return (server.attention || []).some((item) => /critical|fault|non-recoverable/i.test(item));
  }

  function toneFor(server) {
    if (server.state === "unreachable") return "fault";
    if (server.state === "attention") return criticalAttention(server) ? "fault" : "warn";
    if (server.state === "ok") return "ok";
    if (server.state === "off") return "off";
    return "unknown";
  }

  function stateLabel(server) {
    if (server.checking && !server.checked) return "Checking…";
    if (server.state === "attention") return (criticalAttention(server) ? "CRITICAL" : "WARNING") + " - needs attention";
    return LABELS[server.state] || server.state || "Unknown";
  }

  function ago(epoch, now) {
    if (!epoch) return "never";
    const seconds = Math.max(0, Math.round(now - epoch));
    if (seconds < 45) return "just now";
    if (seconds < 3600) return Math.round(seconds / 60) + " min ago";
    if (seconds < 86400) return Math.round(seconds / 3600) + " h ago";
    return Math.round(seconds / 86400) + " d ago";
  }

  function countsLine(counts, total) {
    if (!total) return "No servers configured";
    const parts = [];
    [["attention", "need attention", "needs attention"], ["unreachable", "unreachable", "unreachable"],
      ["off", "off", "off"], ["ok", "healthy", "healthy"], ["unknown", "not checked yet", "not checked yet"]]
      .forEach(([key, many, one]) => {
        const n = (counts || {})[key] || 0;
        if (n) parts.push(n + " " + (n === 1 ? one : many));
      });
    return total + (total === 1 ? " server" : " servers") + (parts.length ? ": " + parts.join(", ") : "");
  }

  function factsFor(server) {
    const facts = [];
    if (server.power) facts.push(["Power", server.power]);
    if (server.hottest && server.hottest.value !== undefined) {
      facts.push(["Hottest", server.hottest.name + " " + server.hottest.value + " °C"]);
    }
    if (server.fan_mode) facts.push(["Fans", server.fan_mode]);
    if (server.bmc) facts.push(["BMC", server.bmc + (server.board ? " · " + server.board : "")]);
    if (server.sel_percent_used) facts.push(["Event log", server.sel_percent_used + " full"]);
    return facts;
  }

  // One line for the console's compact list: the agent's note, else what is wrong, else the facts.
  function compactLine(server, note) {
    if (note) return note;
    if (server.error) return server.error;
    if ((server.attention || []).length) return server.attention.join("; ");
    const facts = factsFor(server).filter(([label]) => label !== "BMC").map(([label, value]) => label + " " + value);
    return facts.join(" · ") || stateLabel(server);
  }

  function askQuestion(server) {
    if (server.state === "unreachable") {
      return "Why can't the hub reach " + server.name + "'s BMC, and how do I fix it?";
    }
    if (server.state === "attention") {
      return "Look into " + server.name + ": " + (server.attention || []).join("; ") + ". What is wrong and what should I do?";
    }
    return "Give me a health report for " + server.name + ".";
  }

  function hubLink(params) {
    return "/hub.html?" + new URLSearchParams(params).toString();
  }

  function routineScrollRequested(search) {
    return new URLSearchParams(search || "").get("routine") === "1";
  }

  // The server a #server-<name> link focuses on, if it is one of `names`; otherwise none (all servers).
  function focusFrom(hash, names) {
    const match = /^#server-(.+)$/.exec(hash || "");
    if (!match) return null;
    let name = match[1];
    try { name = decodeURIComponent(name); } catch { /* keep it as typed */ }
    return (names || []).find((known) => known === name || known === match[1]) || null;
  }

  // Whether a line of the summary names this server. The summary's steps are plain text with no server
  // field, so this is a whole-name match: "x9" does not match "x9-lab", but does match "x9's".
  function mentions(line, name) {
    const escaped = String(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    return new RegExp("(^|[^A-Za-z0-9_-])" + escaped + "(?![A-Za-z0-9_-])", "i").test(String(line || ""));
  }

  // The fleet summary cut down to one server: its own line, and the steps and loose lines that name it
  // or name no server at all ("Archive both servers' event logs"). Only lines that name other servers
  // and not this one are left out.
  function focusedSummary(summary, name, names) {
    const s = summary || {};
    const others = (names || []).filter((known) => known !== name);
    const keep = (line) => mentions(line, name) || !others.some((known) => mentions(line, known));
    const next = (s.next || []).filter(keep);
    return { note: (s.servers || {})[name] || "", next, other: (s.other || []).filter(keep),
      skipped: (s.next || []).length - next.length };
  }

  function summaryQuestion(name) {
    return "Summarize " + name + " for me: its state, what needs attention and what I should do next.";
  }

  // The parts of a card that do their own thing on a click; a click anywhere else selects the card.
  const CARD_CONTROLS = "a, button, input, select, textarea, label, summary, details, [role='button'], [tabindex]";

  function selectsCard(target) {
    return !(target && typeof target.closest === "function" && target.closest(CARD_CONTROLS));
  }

  function observedPower(power) {
    const value = String(power || "").toLowerCase();
    return value === "on" || value === "off" ? value : "unknown";
  }

  // The fleet dot is a power indicator: what it shows and how it is read out.
  function powerIndicator(power) {
    const state = observedPower(power);
    return { state, label: state === "unknown" ? "Power unknown" : "Power " + state };
  }

  function bmcPowerAvailability(power) {
    const state = observedPower(power);
    return {
      on: state === "off",
      soft: state === "on",
      reset: state === "on",
      cycle: state === "on",
      off: state === "on",
    };
  }

  function powerUnavailableReason(action, power) {
    const state = observedPower(power);
    if (state === "unknown") return "The BMC has not reported whether the server is on or off.";
    if (action === "on" && state === "on") return "The server is already on.";
    if (action !== "on" && state === "off") return "The server is already off.";
    return "";
  }

  function memtestAvailability(server) {
    const power = observedPower(server && server.power);
    const image = typeof (server && server.memtest_image) === "string" ? server.memtest_image.trim() : "";
    if (power === "on") {
      return { available: false, state: "on", image,
        reason: "Power down this server before running memtest." };
    }
    if (power !== "off") {
      return { available: false, state: "unknown", image,
        reason: "Power state is unknown. Confirm this server is powered off before running memtest." };
    }
    if (!image) {
      return { available: false, state: "unconfigured", image: "",
        reason: "No memtest image is configured for this server. Set memtest_image under vmedia_sources in bmc-targets.ini." };
    }
    return { available: true, state: "ready", image, reason: "" };
  }

  function memtestUnavailableReason(server) {
    return memtestAvailability(server).reason;
  }

  function memtestConfirmation(server) {
    const route = server.endpoint || {};
    const destination = server.host + ", IPMI port " + route.ipmi_port +
      (route.redfish && route.redfish !== "off" ? ", Redfish " + route.redfish : "");
    const image = String(server.memtest_image || "").trim();
    return "Run memtest on " + server.name + " (BMC " + destination + ")?\n\n" +
      "Server: " + server.name + "\n" +
      "Image: " + image + "\n" +
      "Boot intent: one-time CD boot override (next boot only)\n\n" +
      "The hub will re-check that the BMC reports power off before mounting and will refuse with " +
      "no reset or power-off if the server is powered on or unknown.";
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { toneFor, stateLabel, ago, countsLine, factsFor, compactLine, askQuestion, hubLink,
      focusFrom, routineScrollRequested, mentions, focusedSummary, summaryQuestion, selectsCard, observedPower, powerIndicator,
      criticalAttention, bmcPowerAvailability, powerUnavailableReason,
      memtestAvailability, memtestUnavailableReason, memtestConfirmation };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  // ---- shared -------------------------------------------------------------------------------

  const $ = (id) => document.getElementById(id);
  const nowSeconds = () => Date.now() / 1000;

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === undefined || value === null) return;
      if (key === "class") node.className = value; else node.setAttribute(key, value);
    });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  async function api(path, options) {
    const response = await fetch("/hub/api/" + path, Object.assign({
      credentials: "same-origin", headers: { "Content-Type": "application/json" } }, options || {}));
    if (response.status === 401) {
      const error = new Error("signed out");
      error.status = 401;
      throw error;
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(data.error || "HTTP " + response.status);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  // Long list items are cut to two lines until clicked, and buttons keep one width across their
  // labels (page_controls.js). Without it (the console's Overview), plain items and labels.
  function fillList(list, lines, options) {
    if (root.kvmControls) return root.kvmControls.clampList(list, lines, options);
    list.replaceChildren(...lines.map((line, index) => {
      const item = el("li", {}, line);
      if (options && options.decorate) options.decorate(item, index);
      return item;
    }));
    list.hidden = !lines.length;
    return list;
  }

  function setLabel(button, labels, current) {
    if (root.kvmControls) root.kvmControls.setLabel(button, labels, current);
    else button.textContent = labels[current];
  }

  function noteFor(data, name) {
    const summary = data.summary;
    return summary && summary.servers ? summary.servers[name] : undefined;
  }

  // ---- console Overview: compact list -------------------------------------------------------

  function renderCompact(data, assigned) {
    const section = $("fleet-section");
    const list = $("fleet-list");
    const focus = $("console-server");
    // A named BMC console takes priority over the hub's physically cabled machine.
    const match = /^#console=([^&]+)$/.exec(root.location?.hash || "");
    let target = assigned;
    if (match) {
      try { target = decodeURIComponent(match[1]); } catch { target = null; }
    }
    const selected = focus && data.servers?.find(server => server.name === target);
    if ($("console-alert-heading")) $("console-alert-heading").textContent = match ? "Hub alerts" : "Console alerts";
    if ($("console-machine-heading")) $("console-machine-heading").textContent = match ? "Hub machine status" : "Machine status";
    if (focus) {
      focus.replaceChildren();
      focus.hidden = !selected;
    }
    section.hidden = !data.total;
    if (!data.total) { list.replaceChildren(); return; }
    $("fleet-meta").textContent = countsLine(data.counts, data.total);
    const headline = data.summary && data.summary.status === "ok" ? data.summary.headline : "";
    $("fleet-headline").textContent = headline || "";
    $("fleet-headline").hidden = !headline;
    list.replaceChildren();
    data.servers.forEach((server) => {
      const item = el("li", { "data-tone": toneFor(server) });
      const title = el("a", { class: "record-title fleet-name", href: "/servers.html#server-" + server.name },
        server.name);
      const head = el("div", { class: "fleet-row-head" });
      head.appendChild(title);
      head.appendChild(el("span", { class: "status-badge", "data-tone": toneFor(server) }, stateLabel(server)));
      item.appendChild(head);
      // For the selected machine, show its live findings ahead of any generated summary.
      const current = server === selected;
      item.appendChild(el("span", { class: "fleet-line" }, compactLine(server, current ? null : noteFor(data, server.name))));
      if (current && server.attention?.length) {
        const facts = factsFor(server).map(([label, value]) => label + " " + value);
        if (facts.length) item.appendChild(el("span", { class: "record-meta" }, facts.join(" · ")));
      }
      (current ? focus : list).appendChild(item);
    });
  }

  // While the hub cannot be read, the list keeps its last state but says it may be out of date.
  function markCompactStale(stale) {
    const note = $("fleet-stale");
    if (note) note.hidden = !stale;
    $("fleet-list").dataset.stale = stale ? "true" : "false";
    const focus = $("console-server");
    if (focus) {
      focus.dataset.stale = String(stale);
      focus.hidden = stale || !focus.children.length;
    }
  }

  function startCompact() {
    // In the console, console_status.js already reads /hub/api/fleet every 15 s and publishes it
    // with "console:status": render from that rather than poll the same document a second time.
    if (typeof root.consoleFleetBmc === "function") {
      let shown = null;
      let assigned = null;
      function refocus() {
        if (!shown) return;
        renderCompact(shown, assigned);
        markCompactStale($("fleet-list").dataset.stale === "true");
      }
      root.addEventListener?.("hashchange", refocus);
      // Use the saved rack mapping only. The shared console has no target of its own.
      const scene = document.querySelector(".rack-scene");
      function readLayout(layout) {
        const item = layout?.racks?.flatMap(rack => rack.items).find(entry => entry.console === true);
        const next = item?.server || null;
        if (next === assigned) return;
        assigned = next;
        refocus();
      }
      readLayout(scene?.rackLayout);
      scene?.addEventListener("rack:layout", event => readLayout(event.detail));
      document.addEventListener("console:status", (event) => {
        const state = event.detail || {};
        if (state.fleet && state.fleet !== shown) {
          shown = state.fleet;
          renderCompact(state.fleet, assigned);
          markCompactStale(false);
        } else if (!state.fleet && state.failed && state.failed.fleet) {
          markCompactStale(true);
        }
      });
      return;
    }
    let timer = null;
    const tick = async () => {
      clearTimeout(timer);
      let delay = pollDelay(15000);
      try {
        renderCompact(await api("fleet"));
        markCompactStale(false);
      } catch (error) {
        // No kvm-hub yet (404), hub restarting (502) or a hub session problem (401; the console's own
        // status poll sends an expired session to the sign-in page): keep the last list, flag it, and
        // keep asking, more slowly, so the list recovers once the hub answers again.
        markCompactStale(true);
        delay = 60000;
      }
      if (!document.hidden) timer = setTimeout(tick, delay);  // hidden: visibilitychange resumes
    };
    document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
    tick();
  }

  // ---- Servers page ---------------------------------------------------------------------------

  const page = { data: null, recovery: null, timer: null, role: null, focus: null, generation: 0 };
  let routineScrollPending = false;

  function showError(error) {
    const box = $("fleet-error");
    box.textContent = error ? String(error.message || error) : "";
    box.hidden = !error;
  }

  // `focus` is the server the page is focused on (#server-<name>), or null for the whole fleet.
  function renderSummary(data, focus) {
    const summary = data.summary;
    const written = summary && summary.status === "ok";
    const agentOn = data.agent && data.agent.provider !== "off";
    const names = data.servers.map((server) => server.name);
    const part = focus ? focusedSummary(summary, focus, names) : null;
    const card = $("summary-card");
    card.dataset.state = data.summary_running ? "running" : written ? "ok" : "empty";
    $("summary-title").textContent = focus ? "Agent summary · " + focus : "Fleet summary";
    $("summary-headline").textContent = written ? (focus ? part.note || "The last summary had no line for " + focus + "." :
      summary.headline) :
      agentOn ? (data.summary_running ? "The agent is reading the latest checks…" : "No summary yet.") :
        "Turn on the hub agent to get a written summary of every server.";
    const meta = [];
    if (summary && summary.epoch) {
      meta.push("Written " + ago(summary.epoch, nowSeconds()) + (summary.model ? " by " + summary.model : ""));
      if (summary.requested_by) meta.push(summary.requested_by === "fleet change" ? "after a change" :
        "asked by " + summary.requested_by);
    }
    if (data.summary_running) meta.push("rewriting now…");
    if (focus && written) {
      meta.push("from the fleet summary" + (part.skipped ? "; " + part.skipped + (part.skipped === 1 ? " step is" : " steps are") +
        " about other servers" : ""));
    }
    $("summary-meta").textContent = meta.join(" · ");
    $("summary-stale").hidden = !(summary && summary.stale && !data.summary_running && summary.status === "ok");

    fillList($("summary-next"), (focus ? part.next : summary && summary.next) || [], { key: "summary-next" });
    const other = $("summary-other");
    other.textContent = ((focus ? part.other : summary && summary.other) || []).join("\n");
    other.hidden = !other.textContent;
    const failed = summary && summary.error;
    $("summary-error").textContent = failed ? "Last attempt failed" + (summary.error_time ? " (" + summary.error_time + ")" : "") +
      ": " + summary.error : "";
    $("summary-error").hidden = !failed;

    const rewrite = $("summary-rewrite");
    rewrite.hidden = !agentOn;
    rewrite.disabled = !!data.summary_running;
    // Focused, the button still rewrites the whole fleet's summary (one model call, the same rate limit).
    setLabel(rewrite, { idle: (summary ? "Rewrite " : "Write ") + (focus ? "fleet summary" : "summary"), busy: "Writing…" },
      data.summary_running ? "busy" : "idle");
    const open = $("summary-open");
    open.hidden = !(summary && summary.conversation);
    if (summary && summary.conversation) open.href = hubLink({ conversation: summary.conversation });
    $("summary-setup").hidden = agentOn;
    // A fresh summary of just this server is a chat question the person sends from the Hub page, never automatic.
    const ask = $("summary-ask");
    ask.hidden = !(focus && agentOn);
    if (focus) {
      ask.textContent = "Ask the agent about " + focus;
      ask.href = hubLink({ ask: summaryQuestion(focus) });
    }
  }

  // Tell routine.js (and anything else on the page) which server the page is focused on.
  function publishFocus(name) {
    if (page.focus === name) return;
    page.focus = name;
    root.kvmServerFocus = name;
    if (typeof root.CustomEvent === "function") {
      document.dispatchEvent(new root.CustomEvent("servers:focus", { detail: { server: name } }));
    }
  }

  // A modified or middle click opens a link in a new tab or window as usual.
  function modified(event) {
    return !!event && (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button > 0);
  }

  function showAll(event) {
    if (modified(event)) return;
    if (event) event.preventDefault();
    const url = location.pathname + location.search;
    if (root.history && typeof root.history.pushState === "function") root.history.pushState(null, "", url);
    else location.hash = "";
    if (page.data) renderPage(page.data);
  }

  // Focus the page on another server (its card's title link, or a click on its card). A history entry
  // rather than a hash change, so the browser does not jump to the card before it moves to the top.
  function selectServer(name, event) {
    if (modified(event)) return;
    if (event) event.preventDefault();
    const hash = "#server-" + encodeURIComponent(name);
    if (root.history && typeof root.history.pushState === "function") {
      root.history.pushState(null, "", location.pathname + location.search + hash);
    } else {
      location.hash = hash;
    }
    if (page.data) renderPage(page.data);
    const heading = $("selected-heading");
    if (heading && typeof heading.focus === "function") heading.focus({ preventScroll: true });
    if (typeof root.scrollTo === "function") root.scrollTo(0, 0);
  }

  // Focused, the fleet's header (counts, filter, Check all now) goes below the server's own cards, just
  // above the other servers' cards; otherwise it heads the page. Only that one block moves, and only
  // when the layout changes, so nothing else loses keyboard focus on a poll.
  function arrange(focused) {
    const main = $("servers-main");
    const head = $("fleet-head");
    if (!main || !head || typeof main.insertBefore !== "function") return;
    const layout = focused ? "focused" : "fleet";
    if (main.dataset.layout === layout) return;
    main.dataset.layout = layout;
    main.insertBefore(head, $(focused ? "fleet-empty" : "fleet-error"));
  }

  const powerActions = [
    ["on", "Power on", "Start the server."],
    ["soft", "Shut down", "Ask the operating system to shut down. The operating system can delay or decline the request."],
    ["reset", "Hard reset", "Restart immediately without cutting power or shutting the operating system down cleanly. Unsaved data may be lost."],
    ["cycle", "Power cycle", "Cut power, then restore it and start the server. This is deeper than a hard reset. Unsaved data may be lost."],
    ["off", "Force off", "Cut power immediately. Unsaved data may be lost."],
  ];
  // Keep pending actions and replies with their target across polls and navigation.
  const powerState = new Map();

  function powerStateNote(power) {
    const state = observedPower(power);
    if (state === "on") return "Hard reset keeps power applied; power cycle removes power first.";
    if (state === "off") return "Only Power on is available while the server is off.";
    return "Power actions stay disabled until the BMC reports whether the server is on or off.";
  }

  function powerControls(server) {
    const group = el("div", { class: "fleet-power", role: "group", "aria-label": "Power for " + server.name });
    const state = powerState.get(server.name);
    const route = server.endpoint;
    const available = bmcPowerAvailability(server.power);
    const destination = server.host + ", IPMI port " + route.ipmi_port +
      (route.redfish !== "off" ? ", Redfish " + route.redfish : "");
    for (const [action, label, warning] of powerActions) {
      const button = el("button", { class: action === "off" ? "btn btn-danger-text" : "btn", type: "button" }, label);
      button.title = warning;
      button.disabled = !!state?.busy || !available[action];
      if (state?.busy) button.title = "A power action is already in progress.";
      else if (!available[action]) button.title = powerUnavailableReason(action, server.power);
      button.addEventListener("click", async () => {
        if (powerState.get(server.name)?.busy || !bmcPowerAvailability(server.power)[action]) return;
        if (typeof root.prompt !== "function") return;
        const typed = root.prompt(label + " " + server.name + " (BMC " + destination + ")?\n\n" + warning +
          "\n\nType " + server.name + " to confirm.");
        if (typed !== server.name) return;
        powerState.set(server.name, { busy: true, message: label + " requested…" });
        renderPage(page.data);
        try {
          const confirm = { server: typed, host: server.host, endpoint: route, action };
          await api("bmc/" + encodeURIComponent(server.name) + "/power",
            { method: "POST", body: JSON.stringify({ action, confirm }) });
          powerState.set(server.name, { message: label + " sent. Check the power state after the server responds." });
          refresh(server.name);
        } catch (error) {
          powerState.set(server.name, { error: true, message: label + " unconfirmed: " + error.message });
        }
        renderPage(page.data);
      });
      group.appendChild(button);
    }
    group.appendChild(el("span", { class: "summary-meta fleet-power-note" }, powerStateNote(server.power)));
    if (state) group.appendChild(el("span", { class: state.error ? "fleet-error fleet-power-result" : "summary-meta fleet-power-result",
      role: state.error ? "alert" : "status" }, state.message));
    // Bounded chassis identify (PAR13): one fixed finite duration, target-bound confirmation,
    // disabled while a request is pending. Physical confirmation that the LED is really
    // blinking is a separate observation the page cannot make — it stays an unfilled field.
    const identify = identifyState.get(server.name);
    const identifyButton = el("button", { class: "btn", type: "button" }, "Blink identify LED (15 s)");
    identifyButton.title = "Ask the BMC to blink the chassis identify LED for 15 seconds. " +
      "On a BMC without timed blink the LED stays on until a seconds=0 request turns it off.";
    identifyButton.disabled = !!identify?.busy;
    if (identify?.busy) identifyButton.title = "An identify request is already in progress.";
    identifyButton.addEventListener("click", async () => {
      if (identifyState.get(server.name)?.busy) return;
      if (!root.confirm("Blink the identify LED of " + server.name + " (BMC " + destination + ") for 15 seconds?")) return;
      identifyState.set(server.name, { busy: true, message: "Identify requested…" });
      renderPage(page.data);
      try {
        const confirm = { server: server.name, host: server.host, endpoint: route, seconds: 15 };
        const reply = await api("bmc/" + encodeURIComponent(server.name) + "/identify",
          { method: "POST", body: JSON.stringify({ seconds: 15, confirm }) });
        // Redfish has no timed blink: the driver then says the LED stays on until turned off.
        // Show that note rather than promising an automatic shutoff the target cannot do.
        identifyState.set(server.name, { message: reply.note ? "Identify accepted. " + reply.note
          : "Identify request accepted by the BMC. The LED blinks for 15 seconds." });
      } catch (error) {
        identifyState.set(server.name, { error: true, message: "Identify unconfirmed: " + error.message });
      }
      renderPage(page.data);
    });
    group.appendChild(identifyButton);
    group.appendChild(el("span", { class: "summary-meta fleet-identify-seen" },
      "LED seen blinking: " + (identify?.seen || "not observed")));
    if (identify) group.appendChild(el("span", { class: identify.error ? "fleet-error fleet-power-result" : "summary-meta fleet-power-result",
      role: identify.error ? "alert" : "status" }, identify.message));
    return group;
  }

  // Keep identify pending state with its target across polls and navigation.
  const identifyState = new Map();

  // Keep memtest pending state, stale-check guard and replies with their target across polls.
  const memtestState = new Map();

  function currentMemtestState(server) {
    const state = memtestState.get(server.name);
    if (!state) return null;
    const check = memtestAvailability(server);
    if (state.blocked && (check.available || state.message !== check.reason)) {
      memtestState.delete(server.name);
      return null;
    }
    if (state.stale && !state.busy && server.checked_epoch && server.checked_epoch > (state.submittedEpoch || 0)) {
      const updated = Object.assign({}, state, { stale: false });
      memtestState.set(server.name, updated);
      return updated;
    }
    return state;
  }

  function memtestControls(server) {
    const group = el("div", { class: "fleet-memtest", role: "group", "aria-label": "Memtest for " + server.name });
    const messageId = "fleet-memtest-message";
    const check = memtestAvailability(server);
    const state = currentMemtestState(server);
    const blockedReason = state?.busy ? "A memtest start request is already in progress." :
      !check.available ? check.reason :
      state?.stale ? "Refresh this server (Check now) before another memtest attempt." : "";
    const unavailable = !!blockedReason;
    // Keep the button clickable (aria-disabled instead of native disabled) so both hover and click
    // explain why memtest cannot start when the server is powered on, unknown or unconfigured.
    const button = el("button", {
      class: unavailable ? "btn is-unavailable" : "btn",
      type: "button",
      "aria-describedby": messageId,
    }, "Run memtest");
    if (unavailable) {
      button.setAttribute("aria-disabled", "true");
      button.title = blockedReason;
    } else {
      button.title = "Start a one-time boot into " + check.image + " while this server is powered off.";
    }
    button.addEventListener("click", async () => {
      const current = currentMemtestState(server);
      if (current?.busy) return;
      const fresh = memtestAvailability(server);
      if (!fresh.available) {
        memtestState.set(server.name, { error: true, blocked: true, message: fresh.reason });
        renderPage(page.data);
        return;
      }
      if (current?.stale) {
        memtestState.set(server.name, { error: true, stale: true, submittedEpoch: current.submittedEpoch,
          message: "Refresh this server (Check now) before another memtest attempt." });
        renderPage(page.data);
        return;
      }
      if (!root.confirm(memtestConfirmation(server))) return;
      const ticket = { server: server.name, image: fresh.image, submittedEpoch: server.checked_epoch || 0 };
      memtestState.set(ticket.server, { busy: true, stale: true, submittedEpoch: ticket.submittedEpoch,
        message: "Starting memtest on " + ticket.server + "…" });
      renderPage(page.data);
      try {
        const result = await api("vmedia/" + encodeURIComponent(ticket.server), {
          method: "POST",
          body: JSON.stringify({ action: "memtest", confirm: { server: ticket.server, image: ticket.image } }),
        });
        const evidence = root.KvmVmediaBootEvidence && typeof root.KvmVmediaBootEvidence.bootAcceptedEvidence === "function" ?
          root.KvmVmediaBootEvidence.bootAcceptedEvidence(result, ticket) : null;
        const headline = evidence && evidence.headline ? evidence.headline : "Command accepted; boot result unknown";
        memtestState.set(ticket.server, { stale: true, submittedEpoch: ticket.submittedEpoch,
          message: headline + " Check the server console or screen to confirm memtest started." });
        refresh(ticket.server);
      } catch (error) {
        memtestState.set(ticket.server, { error: true, stale: error.status !== 409,
          submittedEpoch: ticket.submittedEpoch, message: "Memtest refused or failed: " + error.message });
        refresh(ticket.server);
      }
      renderPage(page.data);
    });
    group.appendChild(button);
    if (state?.message) {
      group.appendChild(el("span", {
        id: messageId,
        class: state.error ? "fleet-error fleet-memtest-result" : "summary-meta fleet-memtest-result",
        role: state.error ? "alert" : "status",
      }, state.message));
    } else if (!check.available) {
      group.appendChild(el("span", { id: messageId, class: "summary-meta fleet-memtest-note" }, check.reason));
    } else {
      group.appendChild(el("span", { id: messageId, class: "summary-meta fleet-memtest-note" },
        "Configured image: " + check.image + " (one-time boot; re-checks power off before mounting)."));
    }
    return group;
  }

  // `selectable`: another server's card, which focuses the page on its server when clicked.
  function card(server, data, selectable) {
    const tone = toneFor(server);
    const node = el("article", { class: "fleet-card", id: "server-" + server.name, "data-tone": tone });
    const head = el("header", { class: "fleet-card-head" });
    const title = el("div", { class: "fleet-card-title" });
    const power = powerIndicator(server.power);
    title.appendChild(el("span", { class: "fleet-dot", "data-power": power.state, role: "img",
      "aria-label": power.label, title: power.label }));
    const name = el("h2", {}, selectable ? undefined : server.name);
    if (selectable) {
      // The title is a real link: focusable, Enter selects, and a middle click opens a new tab.
      const link = el("a", { class: "fleet-card-link", href: "#server-" + encodeURIComponent(server.name),
        title: "Show " + server.name + " at the top" }, server.name);
      link.addEventListener("click", (event) => selectServer(server.name, event));
      name.appendChild(link);
      node.dataset.selectable = "true";
      node.addEventListener("click", (event) => {
        if (modified(event) || !selectsCard(event.target)) return;
        const selection = typeof root.getSelection === "function" ? root.getSelection() : null;
        if (selection && !selection.isCollapsed && String(selection)) return;  // selecting text, not the card
        selectServer(server.name, event);
      });
    }
    title.appendChild(name);
    if (power.state === "unknown") title.appendChild(el("span", { class: "fleet-dot-note" }, power.label));
    head.appendChild(title);
    head.appendChild(el("span", { class: "status-badge", "data-tone": tone }, stateLabel(server)));
    node.appendChild(head);
    if (!selectable && server.host) {
      title.appendChild(el("span", { class: "fleet-address" }, "BMC · " + server.host));
    }
    const sub = [server.description, selectable && server.host].filter(Boolean).join(" · ");
    if (sub) node.appendChild(el("p", { class: "fleet-sub" }, sub));

    if (!selectable && data.can_control && server.host && server.endpoint && ["control", "full"].includes(server.access)) {
      node.appendChild(powerControls(server));
      node.appendChild(memtestControls(server));
    }
    const note = noteFor(data, server.name);
    if (note) {
      const box = el("p", { class: "fleet-note" });
      box.appendChild(el("span", { class: "fleet-note-label" }, "Agent"));
      box.appendChild(document.createTextNode(note));
      node.appendChild(box);
    }
    if (server.error) node.appendChild(el("p", { class: "fleet-problem", "data-tone": "fault" }, server.error));
    if ((server.attention || []).length) {
      node.appendChild(fillList(el("ul", { class: "fleet-problems" }), server.attention.map(String),
        { key: "attention:" + server.name }));
    }
    const facts = factsFor(server);
    if (facts.length) {
      const dl = el("dl", { class: "fleet-facts" });
      facts.forEach(([label, value]) => {
        const row = el("div");
        row.appendChild(el("dt", {}, label));
        row.appendChild(el("dd", {}, value));
        dl.appendChild(row);
      });
      node.appendChild(dl);
    }
    if ((selectable || !root.kvmEventReview) && (server.events || []).length) {
      const details = el("details", { class: "fleet-events" });
      details.appendChild(el("summary", {}, "Latest BMC events (" + server.events.length + ")"));
      const list = el("ul");
      server.events.slice().reverse().forEach((event) => list.appendChild(el("li", {},
        [event.date, event.time, event.sensor, event.event].filter(Boolean).join("  "))));
      details.appendChild(list);
      node.appendChild(details);
    }
    const foot = el("footer", { class: "fleet-card-foot" });
    foot.appendChild(el("span", { class: "fleet-checked" }, server.checking ? "Checking…" :
      "Checked " + ago(server.checked_epoch, nowSeconds()) + (server.duration_s ? " (" + server.duration_s + " s)" : "")));
    const actions = el("div", { class: "fleet-actions" });
    const check = el("button", { class: "btn", type: "button" }, "Check now");
    check.disabled = !!server.checking;
    check.addEventListener("click", () => refresh(server.name));
    actions.appendChild(check);
    actions.appendChild(el("a", { class: "btn", href: hubLink({ ask: askQuestion(server) }) }, "Ask the agent"));
    foot.appendChild(actions);
    node.appendChild(foot);
    // Power supplies and the "info needed" marker (hardware_ui.js).
    if (root.hardwareUi) root.hardwareUi.decorateCard(node, server);
    return node;
  }

  function renderPage(data) {
    page.data = data;
    $("fleet-counts").textContent = countsLine(data.counts, data.total);
    const hardware = root.hardwareUi ? root.hardwareUi.fleetLine(data) : "";
    $("fleet-hardware").textContent = hardware;
    $("fleet-hardware").hidden = !hardware;
    $("fleet-poll").textContent = data.total ? "Checked every " + Math.round(data.poll_seconds / 60 * 10) / 10 +
      " min" + (data.agent && data.agent.auto && data.agent.provider !== "off" ? "; the agent rewrites the summary when something changes" : "") : "";
    root.kvmCanControl = !!data.can_control;
    root.kvmFleetServers = Object.fromEntries(data.servers.map(server =>
      [server.name, { host: server.host, endpoint: server.endpoint, access: server.access }]));
    const selectedName = focusFrom(location.hash, data.servers.map(server => server.name));
    const selected = data.servers.find(server => server.name === selectedName);
    arrange(!!selected);
    renderSummary(data, selectedName);
    const grid = $("server-grid");
    const focus = $("selected-card");
    const open = new Set(Array.from(document.querySelectorAll(".fleet-card details[open]")).map(d => d.closest("article").id));
    grid.replaceChildren();
    focus.replaceChildren();
    $("selected-server").hidden = !selected;
    const vitals = $("selected-vitals");
    if (vitals) {
      if (selected && root.kvmServerVitals) {
        root.kvmServerVitals.renderVitalsStrip(vitals, root.kvmServerVitals.serverVitalsModel(selected, {
          pollSeconds: data.poll_seconds,
          recovery: page.recovery,
          nowS: nowSeconds(),
        }));
      } else {
        vitals.replaceChildren();
        vitals.hidden = true;
      }
    }
    $("show-all-servers").setAttribute("href", "/servers.html" + (location.search || ""));
    publishFocus(selectedName);
    root.serialPanel?.select(selected);
    const attentionOnly = new URLSearchParams(location.search).get("filter") === "attention";
    $("filter-attention").setAttribute("aria-pressed", String(attentionOnly));
    const shown = data.servers.filter(server => server !== selected &&
      (!attentionOnly || server.state === "attention" || server.state === "unreachable"));
    function appendCard(parent, server) {
      const node = card(server, data, server !== selected);
      const details = node.querySelector("details");
      if (details && open.has(node.id)) details.open = true;
      parent.appendChild(node);
    }
    if (selected) appendCard(focus, selected);
    shown.forEach(server => appendCard(grid, server));
    $("fleet-empty").hidden = !!selected || shown.length > 0;
    // A filter with no matches must not replace the setup link between polls.
    $("fleet-filter-empty").hidden = !data.servers.length;
    $("fleet-unconfigured").hidden = !!data.servers.length;
    if (routineScrollPending) {
      routineScrollPending = false;
      const routine = $("routine-card");
      if (routine && typeof routine.scrollIntoView === "function") {
        routine.scrollIntoView({ block: "start" });
        routine.tabIndex = -1;
        if (typeof routine.focus === "function") routine.focus({ preventScroll: true });
      }
    }
  }

  async function load() {
    // Only the newest load renders, reports an error or sets the next timer.
    const generation = ++page.generation;
    clearTimeout(page.timer);
    try {
      const [fleet, recovery] = await Promise.all([
        api("fleet"),
        api("agent/recovery").catch(() => null),
      ]);
      if (generation !== page.generation) return;
      if (recovery && typeof recovery === "object" && recovery.monitor && typeof recovery.monitor === "object") {
        page.recovery = recovery;
      }
      renderPage(fleet);
      showError(null);
    } catch (error) {
      if (error.status === 401) {
        location.href = "/login.html?next=" + encodeURIComponent("/servers.html");
        return;
      }
      if (generation !== page.generation) return;
      showError(error);
    }
    const busy = page.data && (page.data.summary_running || page.data.servers.some((s) => s.checking));
    // A hidden tab sets no timer: visibilitychange loads again when it is shown.
    if (!document.hidden) page.timer = setTimeout(load, busy ? 2500 : pollDelay(15000));
  }

  async function refresh(name) {
    try {
      await api("fleet/refresh", { method: "POST", body: JSON.stringify(name ? { server: name } : {}) });
    } catch (error) {
      showError(error);
    }
    load();
  }

  async function rewrite() {
    try {
      await api("fleet/summary", { method: "POST" });
    } catch (error) {
      showError(error);
    }
    load();
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (document.body.dataset.page === "servers") {
      $("filter-attention").addEventListener("click", () => {
        const params = new URLSearchParams(location.search);
        if (params.get("filter") === "attention") params.delete("filter"); else params.set("filter", "attention");
        location.search = params.toString();
      });
      $("refresh-all").addEventListener("click", () => refresh(null));
      $("summary-rewrite").addEventListener("click", rewrite);
      $("show-all-servers").addEventListener("click", showAll);
      routineScrollPending = routineScrollRequested(location.search);
      if (routineScrollPending && root.history && typeof root.history.replaceState === "function") {
        const params = new URLSearchParams(location.search);
        params.delete("routine");
        const query = params.toString();
        root.history.replaceState(null, "", location.pathname + (query ? "?" + query : "") + location.hash);
      }
      // Before the first answer: a #server- link most likely names a server, so lay the page out for it.
      arrange(/^#server-./.test(location.hash || ""));
      document.addEventListener("hardware:changed", () => load());
      document.addEventListener("kvm-temp-unit", () => { if (page.data) renderPage(page.data); });
      document.addEventListener("visibilitychange", () => { if (!document.hidden) load(); });
      if (typeof root.addEventListener === "function") {
        root.addEventListener("hashchange", () => { if (page.data) renderPage(page.data); });
        // Back after "Show all servers" (a pushState entry) returns to the focused view.
        root.addEventListener("popstate", () => { if (page.data) renderPage(page.data); });
        root.addEventListener("kvm-ui-prefs", () => { if (!document.hidden) load(); });
      }
      load();
    } else if ($("fleet-list")) {
      startCompact();
    }
  });
})(typeof window !== "undefined" ? window : globalThis);
