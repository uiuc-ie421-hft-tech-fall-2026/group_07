// Read-only event snapshots. The routine service alone owns archive and clear approvals.
(function (root) {
  "use strict";
  const LIMIT = 500, SIZE = 10;
  const text = value => typeof value === "string" ? value.slice(0, 512).trim() : "";

  function timestamp(value) {
    // Reject rollover dates and arbitrary firmware text. Never invent a zone for SEL time.
    const iso = /^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.\d+)?)?(Z|[+-]\d\d:?\d\d)?$/.exec(value);
    const sel = /^(\d\d?)\/(\d\d?)\/(\d{4}|\d\d) (\d\d?):(\d\d)(?::(\d\d))?$/.exec(value);
    if (!iso && !sel) return null;
    const [, year, month, day, hour, minute, second = "00"] =
      iso || [null, sel[3].padStart(4, "20"), sel[1], sel[2], ...sel.slice(4)];
    const date = new Date(Date.UTC(+year, month - 1, +day, +hour, +minute, +second));
    if (date.getUTCFullYear() !== +year || date.getUTCMonth() !== month - 1 || date.getUTCDate() !== +day ||
        +hour > 23 || +minute > 59 || +second > 59) return null;
    const normal = date.toISOString().slice(0, 19);
    if (!iso?.[7]) return normal;
    const absolute = Date.parse(normal + iso[7]);
    return Number.isFinite(absolute) ? new Date(absolute).toISOString() : null;
  }

  function normalize(event) {
    const rawTime = text(event.ts) || [text(event.date), text(event.time)].filter(Boolean).join(" ");
    const message = text(event.message) || [text(event.sensor), text(event.event)].filter(Boolean).join(" · ");
    let severity = text(event.severity).toLowerCase();
    severity = { warn: "warning", crit: "critical" }[severity] || severity;
    if (!["critical", "warning", "ok", "error", "info"].includes(severity)) {
      severity = /non[- ]?critical|warn/i.test(message) ? "warning" :
        /critical|fail|fatal/i.test(message) ? "critical" : "unknown";
    }
    const category = ["temperature", "fan", "voltage", "power", "memory", "processor", "storage", "boot"]
      .find(kind => message.toLowerCase().includes(kind)) || "other";
    const id = Number.isSafeInteger(event.id) ? String(event.id) : text(event.id);
    const log = text(event.log);
    const identity = id ? (log ? JSON.stringify([log, id]) : id) : JSON.stringify([log, rawTime, message, severity]);
    // Why an event has no time, when the source says (an IPMI event logged before the BMC clock was set).
    const timeNote = text(event.time_note);
    return { identity,
      time: timestamp(rawTime), timeNote, severity, category, message };
  }

  // Each poll supplies a fresh bounded snapshot. Only pages within one generation
  // are merged. An empty snapshot must discard the entire previous log.
  function timeline(target, generation, pages) {
    const entries = new Map();
    for (const page of pages) {
      if (page.target !== target || page.generation !== generation || !Array.isArray(page.events)) continue;
      for (const event of page.events.slice(-LIMIT)) {
        if (!event || typeof event !== "object") continue;
        const row = normalize(event);
        if (page.acknowledgement_supported === true && typeof event.acknowledged === "boolean") {
          row.acknowledged = event.acknowledged;
        }
        entries.set(row.identity, row);
        if (entries.size > LIMIT) entries.delete(entries.keys().next().value);
      }
    }
    // Newest first. When the device supplies no time keep its newest records first.
    return [...entries.values()].reverse().sort((a, b) => (b.time || "").localeCompare(a.time || ""));
  }

  function pageOf(records, filter, page) {
    const query = filter.trim().toLowerCase();
    const matching = records.filter(item =>
      [item.message, item.severity, item.category, item.time || ""].some(s => s.toLowerCase().includes(query)));
    const pages = Math.max(1, Math.ceil(matching.length / SIZE));
    const index = Math.max(0, Math.min(page, pages - 1));
    return { index, pages, count: matching.length, rows: matching.slice(index * SIZE, (index + 1) * SIZE) };
  }

  // Do not export identifiers, messages, hostnames, unrecognized severity text or raw firmware objects.
  function exportPage(page) {
    return JSON.stringify(page.rows.map(({ time, severity, category }) => ({ time, severity, category })), null, 2);
  }

  function attach(container, list) {
    const make = (tag, cls, label) => {
      const el = document.createElement(tag);
      el.className = cls;
      el.textContent = label;
      return el;
    };
    const button = label => {
      const el = make("button", "btn btn-sm", label);
      el.type = "button";
      return el;
    };
    const tools = make("div", "button-row", "");
    const query = make("input", "text-input", "");
    query.type = "search";
    query.placeholder = "Filter recent events";
    query.setAttribute("aria-label", query.placeholder);
    query.maxLength = 128;
    const previous = button("Previous"), next = button("Next"), save = button("Export page");
    const count = make("span", "note", "");
    count.setAttribute("role", "status");
    const archive = make("a", "btn btn-sm", "Review archived clears");
    // On Servers, keep the selected target in the fragment while navigating.
    const routine = document.getElementById("routine-card");
    if (routine) archive.onclick = event => {
      event.preventDefault();
      routine.scrollIntoView({ block: "start" });
      routine.tabIndex = -1;
      routine.focus({ preventScroll: true });
    };
    const ack = button("Acknowledge");
    ack.disabled = true;
    ack.title = "Acknowledgement is unavailable on this connection.";
    const actions = make("div", "button-row", "");
    actions.append(save, ack, archive);
    tools.append(query, previous, next, count);
    const source = make("p", "note", "");
    container.replaceChildren(source, tools, actions, make("p", "note",
      "JSON includes only the time, severity and category on this page. Filtering leaves the log unchanged. Acknowledgement changes are unavailable."));
    let records = [], visible, index = 0, generation = 0;

    function draw() {
      visible = pageOf(records, query.value, index);
      index = visible.index;
      previous.disabled = index === 0;
      next.disabled = index + 1 >= visible.pages;
      save.disabled = !visible.rows.length;
      count.textContent = visible.count + " of " + records.length + " · Page " + (index + 1) + " of " + visible.pages;
      list.replaceChildren();
      for (const item of visible.rows) {
        const li = make("li", "", "");
        li.dataset.tone = { critical: "fault", error: "fault", warning: "warn", ok: "ok" }[item.severity] || "unknown";
        const untimed = item.timeNote ? item.timeNote[0].toUpperCase() + item.timeNote.slice(1) : "Time unavailable";
        const meta = [item.time || untimed, item.severity, item.category];
        if (item.acknowledged !== undefined) meta.push(item.acknowledged ? "Acknowledged" : "Unacknowledged");
        li.append(make("span", "record-meta", meta.join(" · ")),
                  make("span", "record-title", item.message || "No message"));
        list.appendChild(li);
      }
      if (!visible.rows.length) list.appendChild(make("li", "note", records.length ? "No matching events." : "No events available."));
    }
    query.oninput = () => { index = 0; draw(); };
    previous.onclick = () => { index--; draw(); };
    next.onclick = () => { index++; draw(); };
    save.onclick = () => {
      if (!visible?.rows.length) return;
      const link = document.createElement("a");
      link.download = "reviewed-events.json";
      link.href = URL.createObjectURL(new Blob([exportPage(visible)], { type: "application/json" }));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };

    function clear() {
      records = [];
      index = 0;
      visible = null;
      list.replaceChildren();
      query.value = "";
      container.hidden = true;
      save.disabled = true;
    }
    clear();
    return { clear, update(target, snapshot) {
      if (target && snapshot?.server && snapshot.server !== target) {
        clear();
        throw new Error("Event source changed. Refresh the server.");
      }
      generation++;
      source.textContent = "Event source · " + (target || "Hub BMC");
      records = timeline(target, generation, [{ target, generation, events: snapshot?.events,
        acknowledgement_supported: snapshot?.acknowledgement_supported }]);
      archive.href = target ? "/servers.html?routine=1#server-" + encodeURIComponent(target) : "/servers.html#routine-card";
      container.hidden = false;
      draw();
    } };
  }

  function selected(panel, review, notice, reload, fetchLog) {
    let server = null, sequence = 0;
    async function load() {
      const requested = server, current = ++sequence;
      review.clear();
      if (!requested || !panel.open) return;
      notice.textContent = "Reading events…";
      reload.disabled = true;
      try {
        const response = await fetchLog("/hub/api/bmc/" + encodeURIComponent(requested) + "/events",
                                        { credentials: "same-origin" });
        if (!response.ok) throw new Error("Unavailable");
        const data = await response.json();
        if (current !== sequence) return;
        if (data?.server !== requested || !Array.isArray(data.events)) throw new Error("Wrong server");
        review.update(requested, data);
        notice.textContent = "Recent events · " + requested;
      } catch {
        if (current === sequence) notice.textContent = "Unable to read events. Try refreshing.";
      } finally {
        if (current === sequence) reload.disabled = false;
      }
    }
    panel.ontoggle = reload.onclick = load;
    return name => {
      if (name === server) return;
      server = name;
      panel.hidden = !name;
      notice.textContent = "";
      return load();
    };
  }

  if (typeof module !== "undefined") module.exports = { timeline, pageOf, exportPage, selected, attach };
  if (typeof document === "undefined") return;
  root.kvmEventReview = { attach };
  document.addEventListener("DOMContentLoaded", () => {
    const node = id => document.getElementById(id);
    const panel = node("selected-events");
    if (!panel) return;
    const select = selected(panel, attach(node("event-tools"), node("event-rows")),
      node("event-notice"), node("event-reload"), fetch);
    document.addEventListener("servers:focus", event => select(event.detail?.server));
    select(root.kvmServerFocus);
  });
})(globalThis);
