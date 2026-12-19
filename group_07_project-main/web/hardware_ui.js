// Power supplies and hardware profiles on the Servers page (servers.html), with servers.js.
//
// Each server card gets a power supply line ("Power supplies: 1 of 2 intended detected in 2
// bays · 1 OK, 1 not detected", each supply's state underneath) and, when the hub has open
// questions about the server's hardware, an "info needed" triangle. The triangle is drawn in the accent colour, not
// the warning or fault colours: a missing answer is not a hardware fault. It opens the "Fill in
// server info" panel: the open questions (confirm the guess, enter a value, or skip), the whole
// profile with where each fact came from, and for admins "Look up with AI". Other roles read it.
// Reads and writes kvm-hub's /hub/api/hardware/<server> (services/kvm-hub/hardware_profile.py).
(function (root) {
  "use strict";

  const SOURCES = { smbios: "BMC SMBIOS", spec: "Board spec", fru: "FRU", redfish: "Redfish", bmc: "BMC", inventory: "Inventory", config: "Config",
    manual: "Admin", ai: "AI guess", default: "Default" };
  const STATUS_LABELS = { ok: "OK", fault: "Fault", warning: "Warning", not_detected: "Not detected", unknown: "Unknown" };

  // ---- pure helpers (exported for tests) --------------------------------------------------

  function plural(n, one, many) {
    return n + " " + (n === 1 ? one : many);
  }

  function sourceLabel(entry) {
    if (!entry || !entry.source) return "Unknown";
    const label = SOURCES[entry.source] || entry.source;
    if (entry.state === "guessed") return label + " · unconfirmed";
    if (entry.confirmed && entry.source !== "manual") return label + " · confirmed";
    return label;
  }

  // "Power supplies: 1 of 2 intended detected in 2 bays · ...".  The expected key is the
  // reviewed intended count; bay_count is only chassis capacity.  Unreviewed provenance is shown,
  // never silently promoted into intent.
  function psuText(ps) {
    if (!ps) return "";
    if (ps.error) return "Power supplies: not readable (" + ps.error + ")";
    let text = "Power supplies: " + (ps.text || plural(ps.detected || 0, "detected", "detected"));
    if (ps.expected !== null && ps.expected !== undefined && ps.expected_confirmed === false) {
      text += " (intended count: " + (ps.expected_source === "ai" ? "AI guess" : SOURCES[ps.expected_source] ||
        ps.expected_source) + ", unconfirmed)";
    }
    return text;
  }

  function psuTone(ps) {
    if (!ps || ps.error) return "unknown";
    if (ps.fault) return "fault";
    if (ps.warning || ps.expectation_conflict || ps.redundancy === "lost" || ps.redundancy === "unverified" ||
        (ps.redundancy === undefined && ps.expected !== null && ps.expected !== undefined &&
         (ps.detected || 0) < ps.expected)) return "warn";
    if (ps.ok) return "ok";
    return "unknown";
  }

  function presenceText(value) {
    return value === true ? "present" : value === false ? "absent" : "presence unknown";
  }

  function healthText(value) {
    return value ? "health " + value : "health unknown";
  }

  function supplyTone(supply) {
    if (!supply) return "unknown";
    if (supply.status === "fault") return "fault";
    if (supply.status === "warning") return "warn";
    if (supply.status === "not_detected") return supply.affects_redundancy === false ? "unknown" : "warn";
    return supply.status === "ok" ? "ok" : "unknown";
  }

  function supplyLine(supply) {
    const independent = [];
    if (supply && Object.prototype.hasOwnProperty.call(supply, "presence")) independent.push(presenceText(supply.presence));
    if (supply && Object.prototype.hasOwnProperty.call(supply, "health")) independent.push(healthText(supply.health));
    return supply.name + ": " + [STATUS_LABELS[supply.status] || supply.status].concat(independent,
      [supply.model, supply.capacity_w && supply.capacity_w + " W"]).filter(Boolean).join(" · ") +
      (supply.detail ? " · " + supply.detail : "");
  }

  function infoLabel(info) {
    const open = (info && info.open) || 0;
    return open ? "Info needed: " + plural(open, "question", "questions") : "";
  }

  // The fleet-level line under the counts: power supply faults and redundancy findings, and servers
  // needing info.  Legacy payloads only have servers_short; new ones distinguish proven loss from
  // redundancy that cannot yet be verified.
  function fleetLine(data) {
    const power = (data && data.power_supplies) || {};
    const parts = [];
    if (power.servers_with_fault) parts.push(plural(power.servers_with_fault, "server", "servers") +
      " with a power supply fault");
    if (power.servers_lost !== undefined || power.servers_unverified !== undefined) {
      if (power.servers_lost) parts.push(plural(power.servers_lost, "server", "servers") +
        " with lost power supply redundancy");
      if (power.servers_unverified) parts.push(plural(power.servers_unverified, "server", "servers") +
        " with unverified power supply redundancy");
    } else if (power.servers_short) {
      parts.push(plural(power.servers_short, "server", "servers") +
        " with fewer power supplies than intended");
    }
    if (data && data.info_needed) parts.push(plural(data.info_needed, "server needs", "servers need") +
      " info from an admin");
    return parts.join(" · ");
  }

  function guessText(question) {
    if (question.guess === null || question.guess === undefined) return "Not known yet.";
    const bits = [String(question.guess), sourceLabel({ source: question.guess_source, state: question.state })];
    if (typeof question.confidence === "number") bits.push(Math.round(question.confidence * 100) + "% sure");
    return "Current guess: " + bits.join(" · ") + (question.reason ? " (" + question.reason + ")" : "");
  }

  function lookupText(lookup) {
    if (!lookup || !lookup.last) return "";
    if (lookup.status === "error") return "Last AI lookup failed (" + lookup.last + "): " + (lookup.error || "error");
    const filled = (lookup.filled || []).length;
    return "Last AI lookup " + lookup.last + (lookup.model ? " by " + lookup.model : "") + ": " +
      (filled ? plural(filled, "fact", "facts") + " guessed" : "nothing new") + (lookup.status === "cached" ? " (cached)" : "");
  }

  function inventoryLines(view) {
    const info = view.smbios || {};
    const lines = [];
    const cpus = Object.values(info.cpus || {});
    const dimms = Object.entries(info.dimms_mb || {});
    const slots = view.fields.dimm_slots;
    if (info.bios_version) lines.push("BIOS " + info.bios_version);
    if (cpus.length) lines.push(plural(cpus.length, "CPU", "CPUs") + " installed · " + [...new Set(cpus)].join(", "));
    if (dimms.length) {
      const capacity = slots?.state === "known" && slots.value >= dimms.length ? " of " + slots.value : "";
      const total = dimms.reduce((mb, [, size]) => mb + size, 0) / 1024;
      lines.push(total + " GB installed · " + dimms.length + capacity + " DIMMs populated");
    }
    (info.supplies || []).forEach(row => {
      const state = row.present === false ? "Absent" : row.present !== true ? "Presence unknown" :
        row.unplugged ? "Present, unplugged" : "Present";
      lines.push([row.name, state, row.model, row.capacity_w && row.capacity_w + " W", row.health].filter(Boolean).join(" · "));
    });
    return lines;
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { inventoryLines, sourceLabel, psuText, psuTone, supplyTone, supplyLine, presenceText,
      healthText, infoLabel, fleetLine, guessText, lookupText };
  }
  if (typeof document === "undefined" || !document.addEventListener) return;

  // ---- DOM ----------------------------------------------------------------------------------

  function el(tag, attrs, text) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (value === undefined || value === null || value === false) return;
      if (key === "class") node.className = value; else node.setAttribute(key, value === true ? "" : value);
    });
    if (text !== undefined) node.textContent = text;
    return node;
  }

  function triangle() {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", "M12 3 2 21h20L12 3zm0 6v6m0 3v.01");
    path.setAttribute("fill", "none");
    path.setAttribute("stroke", "currentColor");
    path.setAttribute("stroke-width", "2");
    path.setAttribute("stroke-linejoin", "round");
    path.setAttribute("stroke-linecap", "round");
    svg.appendChild(path);
    return svg;
  }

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

  // The marker and the power supply block on one server card (servers.js calls this).
  function decorateCard(node, server) {
    const title = node.querySelector(".fleet-card-title");
    const label = infoLabel(server.info_needed);
    if (title && label) {
      const button = el("button", { class: "info-needed-btn", type: "button", title: label + ". Fill in server info",
        "aria-label": label + " about " + server.name + ". Fill in server info" });
      button.appendChild(triangle());
      button.appendChild(el("span", {}, "Info"));
      button.addEventListener("click", () => openPanel(server.name));
      title.appendChild(button);
    }
    const ps = server.power_supplies;
    const block = el("div", { class: "psu-block", "data-tone": psuTone(ps) });
    if (ps) {
      const details = el("details", { class: "psu-details" });
      details.appendChild(el("summary", {}, psuText(ps)));
      const list = el("ul");
      (ps.supplies || []).forEach((supply) => list.appendChild(el("li", { "data-tone": supplyTone(supply) },
        supplyLine(supply))));
      if (ps.expected === null || ps.expected === undefined) {
        list.appendChild(el("li", { class: "psu-hint" },
          "The reviewed intended supply count is not known: answer it in Server info when someone has reviewed it."));
      }
      details.appendChild(list);
      block.appendChild(details);
    }
    const info = el("button", { class: "btn psu-info-link", type: "button" }, "Server info");
    info.addEventListener("click", () => openPanel(server.name));
    block.appendChild(info);
    const anchor = node.querySelector(".fleet-facts") || node.querySelector(".fleet-card-foot");
    node.insertBefore(block, anchor);
  }

  // ---- the "Fill in server info" panel ---------------------------------------------------------

  const panel = { dialog: null, body: null, server: null, view: null, ai: null, busy: false, message: "" };

  function ensureDialog() {
    if (panel.dialog) return panel.dialog;
    const dialog = el("dialog", { class: "hw-dialog", "aria-label": "Fill in server info" });
    const head = el("div", { class: "hw-head" });
    panel.title = el("h2", {}, "Fill in server info");
    const close = el("button", { class: "btn", type: "button" }, "Close");
    close.addEventListener("click", () => dialog.close());
    head.appendChild(panel.title);
    head.appendChild(close);
    panel.body = el("div", { class: "hw-body" });
    dialog.appendChild(head);
    dialog.appendChild(panel.body);
    dialog.addEventListener("close", () => {
      panel.request = null;
      document.dispatchEvent(new CustomEvent("hardware:changed"));
    });
    document.body.appendChild(dialog);
    panel.dialog = dialog;
    return dialog;
  }

  async function openPanel(server) {
    const dialog = ensureDialog();
    panel.server = server;
    panel.busy = false;
    const request = panel.request = {};
    panel.view = null;
    panel.message = "";
    panel.title.textContent = "Fill in server info · " + server;
    panel.body.textContent = "Loading…";
    if (typeof dialog.showModal === "function" && !dialog.open) dialog.showModal(); else dialog.setAttribute("open", "");
    try {
      const [view, ai] = await Promise.all([api("hardware/" + encodeURIComponent(server)),
        api("ai-status").catch(() => null)]);
      if (request !== panel.request) return;
      panel.ai = ai;
      panel.view = view;
      if (view.first_scan) {
        panel.body.textContent = "Reading hardware from " + server + "…";
        const path = "hardware/" + encodeURIComponent(server);
        let scan = view;
        if (!scan.scanning) scan = await api(path + "/observe", {method: "POST", body: "{}"});
        // If the fleet hook is already scanning, wait for its result without a second BMC login.
        for (let attempt = 0; scan.scanning && attempt < 30; attempt++) {
          await new Promise(resolve => setTimeout(resolve, 2000));
          if (request !== panel.request) return;
          scan = await api(path);
        }
        if (request !== panel.request) return;
        panel.view = scan;
        if (scan.scanning) panel.message = "Inventory is still being read. Reopen the panel for the latest results.";
      }
    } catch (error) {
      if (request !== panel.request) return;
      panel.message = String(error.message || error);
    }
    render();
  }

  async function send(path, body, method) {
    if (panel.busy) return;
    const request = panel.request;
    panel.busy = true;
    panel.message = "";
    render();
    try {
      const payload = Object.assign({ version: panel.view.version }, body || {});
      const data = await api("hardware/" + encodeURIComponent(panel.server) + path,
        { method: method || "POST", body: JSON.stringify(payload) });
      if (request !== panel.request) return;
      if (data.observed?.error) panel.message = data.observed.error;
      panel.view = data.server ? data : panel.view;
      if (data.result && data.result.status) panel.message = lookupText({ last: "now", status: data.result.status,
        filled: data.result.filled, model: data.result.model });
    } catch (error) {
      if (request !== panel.request) return;
      if (error.status === 409 && error.data && error.data.current) {
        panel.view = error.data.current;
        panel.message = "Someone changed this server's info meanwhile; it was reloaded. " + (error.data.error || "");
      } else {
        if (error.data && error.data.server) panel.view = error.data;
        panel.message = String(error.message || error);
      }
    }
    panel.busy = false;
    render();
  }

  function input(field) {
    const id = "hw-" + panel.server + "-" + field.field;
    let control;
    if (field.type === "choice") {
      control = el("select", { id });
      control.appendChild(el("option", { value: "" }, "—"));
      (field.choices || []).forEach((choice) => {
        const option = el("option", { value: choice }, choice);
        if (field.value === choice) option.selected = true;
        control.appendChild(option);
      });
    } else {
      control = el("input", { id, type: field.type === "int" ? "number" : "text", min: field.min, max: field.max,
        spellcheck: "false", value: field.value === null || field.value === undefined ? "" : String(field.value) });
    }
    control.dataset.field = field.field;
    const label = el("label", { class: "hw-field", for: id });
    label.appendChild(el("span", {}, field.label));
    label.appendChild(control);
    return label;
  }

  function readInputs(container) {
    const values = {};
    container.querySelectorAll("[data-field]").forEach((control) => {
      const raw = control.value.trim();
      if (raw === "") return;
      values[control.dataset.field] = control.getAttribute("type") === "number" ? Number(raw) : raw;
    });
    return values;
  }

  function questionNode(question, canEdit) {
    const box = el("section", { class: "hw-question", "data-state": question.state });
    box.appendChild(el("h3", {}, question.prompt));
    box.appendChild(el("p", { class: "hw-help" }, question.help));
    if (question.hint) box.appendChild(el("p", { class: "hw-hint" }, question.hint));
    box.appendChild(el("p", { class: "hw-guess" }, guessText(question)));
    if (!canEdit) return box;
    const fields = el("div", { class: "hw-fields" });
    question.fields.forEach((field) => {
      const shown = Object.assign({}, field);
      if (question.id === "psu_expected" && shown.value === null && question.suggested) shown.value = question.suggested;
      fields.appendChild(input(shown));
    });
    box.appendChild(fields);
    const actions = el("div", { class: "hw-actions" });
    if (question.guess !== null && question.guess !== undefined && question.state === "guessed") {
      const confirm = el("button", { class: "btn btn-primary", type: "button" }, "Confirm " + question.guess);
      confirm.addEventListener("click", () => send("/answer", { question: question.id, action: "confirm" }));
      actions.appendChild(confirm);
    }
    const save = el("button", { class: "btn", type: "button" }, "Save");
    save.addEventListener("click", () => {
      const values = readInputs(fields);
      if (!Object.keys(values).length) {
        panel.message = "Enter a value, or choose Don't know.";
        render();
        return;
      }
      send("/answer", { question: question.id, action: "set", values });
    });
    actions.appendChild(save);
    const skip = el("button", { class: "btn", type: "button" }, "Don't know / skip");
    skip.addEventListener("click", () => send("/answer", { question: question.id, action: "skip" }));
    actions.appendChild(skip);
    box.appendChild(actions);
    return box;
  }

  function profileTable(view, canEdit) {
    const table = el("table", { class: "hw-profile" });
    const head = el("tr");
    ["Fact", "Value", "Source", ""].forEach((label) => head.appendChild(el("th", {}, label)));
    table.appendChild(head);
    Object.entries(view.fields).forEach(([name, entry]) => {
      const row = el("tr", { "data-state": entry.state });
      row.appendChild(el("td", {}, entry.label));
      const value = entry.value === null || entry.value === undefined ? "—" : String(entry.value);
      const cell = el("td", {}, value);
      if (entry.read_value) cell.appendChild(el("small", { class: "hw-read" }, " (BMC reads " + entry.read_value.value + ")"));
      row.appendChild(cell);
      const source = el("td");
      const title = [entry.model, entry.at, typeof entry.confidence === "number" ? Math.round(entry.confidence * 100) + "% sure" : null,
        entry.reason, entry.by].filter(Boolean).join(" · ");
      source.appendChild(el("span", { class: "hw-badge", "data-source": entry.source || "none", "data-state": entry.state,
        title: title || undefined }, sourceLabel(entry)));
      row.appendChild(source);
      const actions = el("td");
      if (canEdit && entry.state === "guessed") {
        const confirm = el("button", { class: "btn hw-small", type: "button" }, "Confirm");
        confirm.addEventListener("click", () => send("/confirm", { fields: [name] }));
        actions.appendChild(confirm);
      }
      if (canEdit) {
        const edit = el("button", { class: "btn hw-small", type: "button" }, "Edit");
        edit.addEventListener("click", () => {
          const answer = typeof root.prompt === "function" ? root.prompt(entry.label + " (empty clears an admin's value)",
            entry.value === null || entry.value === undefined ? "" : String(entry.value)) : null;
          if (answer === null) return;
          const trimmed = answer.trim();
          const fields = {};
          fields[name] = trimmed === "" ? null : /^\d+$/.test(trimmed) ? Number(trimmed) : trimmed;
          send("", { fields }, "PUT");
        });
        actions.appendChild(edit);
      }
      row.appendChild(actions);
      table.appendChild(row);
    });
    return table;
  }

  function render() {
    const body = panel.body;
    if (!body) return;
    body.textContent = "";
    const view = panel.view;
    if (panel.message) body.appendChild(el("p", { class: "hw-message", role: "status" }, panel.message));
    if (!view) return;
    const canEdit = !!view.can_edit;
    if (view.scan_warning && view.scan_warning !== panel.message) {
      body.appendChild(el("p", { class: "hw-note" }, view.scan_warning));
    }
    const lines = inventoryLines(view);
    if (lines.length) {
      body.appendChild(el("h3", { class: "hw-section" }, "BMC inventory"));
      if (view.smbios_at) body.appendChild(el("p", { class: "hw-meta" }, new Date(view.smbios_at).toLocaleString()));
      lines.forEach(line => body.appendChild(el("p", { class: "hw-note" }, line)));
      if (view.smbios.dimms_mb) {
        const details = el("details");
        details.appendChild(el("summary", {}, "Populated DIMM locations"));
        Object.entries(view.smbios.dimms_mb).sort().forEach(([name, mb]) =>
          details.appendChild(el("div", { class: "hw-meta" }, name + " · " + mb / 1024 + " GB")));
        body.appendChild(details);
      }
    }
    body.appendChild(el("p", { class: "hw-intro" }, view.questions.length ?
      "These details still need confirmation. You can skip any you don’t know." :
      "Nothing to fill in for this server."));
    if (!canEdit && view.questions.length) {
      body.appendChild(el("p", { class: "hw-note" }, "Only an admin can answer these: ask an admin."));
    }
    view.questions.forEach((question) => body.appendChild(questionNode(question, canEdit)));
    (view.notes || []).forEach((note) => body.appendChild(el("p", { class: "hw-note" }, note)));
    if ((view.skipped || []).length) {
      const box = el("section", { class: "hw-skipped" });
      box.appendChild(el("h3", {}, "Skipped"));
      view.skipped.forEach((question) => {
        const row = el("p", {}, question.prompt + " ");
        if (canEdit) {
          const reopen = el("button", { class: "btn hw-small", type: "button" }, "Reopen");
          reopen.addEventListener("click", () => send("/answer", { question: question.id, action: "reopen" }));
          row.appendChild(reopen);
        }
        box.appendChild(row);
      });
      body.appendChild(box);
    }
    body.appendChild(el("h3", { class: "hw-section" }, "Hardware profile"));
    body.appendChild(profileTable(view, canEdit));
    const lookup = lookupText(view.lookup);
    if (lookup) body.appendChild(el("p", { class: "hw-meta" }, lookup));
    const actions = el("div", { class: "hw-actions" });
    const observe = el("button", { class: "btn", type: "button" }, "Read from the BMC again");
    observe.addEventListener("click", () => send("/observe", {}));
    actions.appendChild(observe);
    if (canEdit) {
      const usable = !panel.ai || panel.ai.usable !== false;
      const ask = el("button", { class: "btn", type: "button", title: usable ? undefined :
        "Add an API key or a local model endpoint on the Hub page first" }, "Look up with AI");
      ask.disabled = !usable || panel.busy;
      ask.addEventListener("click", () => send("/lookup", {}));
      actions.appendChild(ask);
    }
    body.appendChild(actions);
    body.appendChild(el("p", { class: "hw-meta" }, "AI values are guesses from the model's own knowledge (no web " +
      "search) and stay unconfirmed until an admin confirms them. AI may guess power supply bay capacity, never " +
      "the reviewed intended supply count. An admin's value is never replaced."));
    body.querySelectorAll("button").forEach((button) => { if (panel.busy) button.disabled = true; });
  }

  root.hardwareUi = { decorateCard, fleetLine, openPanel };

  // servers.html#info-<server> opens the panel straight away (the rack view links here).
  document.addEventListener("DOMContentLoaded", () => {
    const match = /^#info-(.+)$/.exec(location.hash || "");
    if (match && document.body.dataset.page === "servers") openPanel(decodeURIComponent(match[1]));
  });
})(typeof window !== "undefined" ? window : globalThis);
