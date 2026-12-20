// Server information panel (PAR11): the focused server's system, management, boot, network,
// users and fan data, read through the hub's named PAR10 routes. Every domain loads
// independently with its own timestamp and error state; a reply arriving after the operator
// switched servers is dropped by generation, never rendered. No credentials are ever
// displayed: the users domain shows account metadata only (the tools themselves carry no
// secrets), and unknown reply keys never render.
(function (root) {
  "use strict";

  // ---- pure helpers (exported for tests) --------------------------------------------------

  // Domains in display order. minimum is the role the hub enforces for the route; the panel
  // uses it only to explain a 403, never to decide whether to ask — a revoked or downgraded
  // session must learn its denial from the hub, not from a stale client-side role copy.
  const DOMAINS = [
    { key: "system", title: "System", route: (s) => "inventory/bmc/" + s, minimum: "viewer" },
    { key: "boot", title: "Boot override", route: (s) => "bmc/" + s + "/boot-device", minimum: "viewer" },
    { key: "network", title: "Management network", route: (s) => "bmc/" + s + "/network", minimum: "operator" },
    { key: "users", title: "BMC accounts", route: (s) => "bmc/" + s + "/users", minimum: "admin" },
    { key: "fans", title: "Fans", route: (s) => "bmc/" + s + "/sensors", minimum: "viewer" },
  ];

  const RANK = { viewer: 0, operator: 1, admin: 2 };

  function emptyDomains() {
    const out = {};
    for (const domain of DOMAINS) out[domain.key] = { state: "loading", at: null, rows: [], error: null };
    return out;
  }

  // A reply becomes rows for its domain, or a bounded error state. System/boot/network/users
  // keys are picked by name: anything the driver adds beyond the reviewed schema does not
  // render, which is the client half of the gateway's field filtering.
  function rowsFor(key, body) {
    if (!body || typeof body !== "object") return [];
    if (key === "system") {
      // get_inventory returns the FRU block under `fru` and BMC firmware under `bmc`;
      // nothing useful sits at the top level besides `server`.
      const rows = [];
      const fru = body.fru && typeof body.fru === "object" ? body.fru : {};
      const product = [fru["Product Manufacturer"], fru["Product Name"]].filter(Boolean).join(" ");
      // Factory-default board values ("To be filled by O.E.M." and friends) are placeholders,
      // not models: a valid product name must never be diluted with one, and even alone the
      // placeholder is not a machine identifier.
      const rawBoard = fru["Board Product"];
      const placeholder = !rawBoard || /to be filled|default string|not specified|^none$/i.test(String(rawBoard).trim());
      const board = placeholder ? null : String(rawBoard).trim();
      // A manufacturer without a product name must not hide the board model — report both.
      const machine = product && board && !product.includes(board) ? product + " / " + board : product || board;
      if (machine) rows.push(["Machine", String(machine)]);
      const serial = fru["Product Serial"] || fru["Board Serial"] || fru["Chassis Serial"];
      if (serial) rows.push(["Serial", String(serial)]);
      if (fru["Product Asset Tag"]) rows.push(["Asset tag", String(fru["Product Asset Tag"])]);
      const bmc = body.bmc && typeof body.bmc === "object" ? body.bmc : {};
      const firmware = bmc["Firmware Revision"] || bmc.firmware;
      if (firmware) rows.push(["BMC firmware", String(firmware)]);
      if (body.error) rows.push(["Note", "inventory read incomplete: " + String(body.error)]);
      return rows;
    }
    if (key === "boot") {
      const rows = [];
      rows.push(["Device", body.device || (body.device_label ? "unknown (" + body.device_label + ")" : "not reported")]);
      if (body.persistent !== undefined) rows.push(["Persistent", body.persistent ? "yes" : "no, one-time"]);
      if (body.efi !== undefined) rows.push(["EFI", body.efi ? "yes" : "no, legacy"]);
      if (body.valid === false) rows.push(["Valid", "override already consumed or expired"]);
      return rows;
    }
    if (key === "network") {
      const rows = [];
      const lan = body.lan || {};
      const ipv4 = lan.ipv4 || {};
      if (ipv4.address) rows.push(["IPv4", ipv4.address + (ipv4.address_source ? " (" + String(ipv4.address_source).toLowerCase() + ")" : "")]);
      const mac = lan["MAC Address"];
      if (mac) rows.push(["MAC", String(mac)]);
      if (lan.gateways && lan.gateways.default_ip) rows.push(["Gateway", String(lan.gateways.default_ip)]);
      // Supermicro reports the mode as {mode, code}; a bare string is fine too, but an
      // object must never render as [object Object].
      const mode = body.interface_mode;
      if (typeof mode === "string" && mode) rows.push(["Interface mode", mode]);
      else if (mode && typeof mode === "object" && mode.mode) rows.push(["Interface mode", String(mode.mode)]);
      return rows;
    }
    if (key === "users") {
      // Account metadata only. There are no passwords in the reply; even if a future driver
      // added one, rows here are built field by field, so it could never render.
      // The IPMI user list carries channel access flags (callin/link auth), not account
      // enablement — neither is rendered as "disabled" because the BMC does not say that.
      return (Array.isArray(body.users) ? body.users : []).map((user) => [
        user.name || ("user " + user.id),
        user.privilege || "unknown privilege",
      ]);
    }
    if (key === "fans") {
      return (Array.isArray(body.sensors) ? body.sensors : [])
        .filter((sensor) => sensor.kind === "fan" || /^fan/i.test(sensor.name || ""))
        .map((sensor) => [
          sensor.name,
          (sensor.value == null ? "unavailable" : sensor.value + (sensor.units ? " " + sensor.units : "")) +
          (sensor.status && sensor.status !== "ok" ? " — " + sensor.status : ""),
        ]);
    }
    return [];
  }

  // How one domain's reply settles: ok rows, a denial explained by the route's role policy,
  // or a bounded error. Status 404 means the server vanished from the target list.
  function settle(domain, status, body) {
    if (status === 200) {
      const rows = rowsFor(domain.key, body);
      return { state: rows.length ? "ok" : "empty", at: Date.now() / 1000, rows, error: null };
    }
    if (status === 401) return { state: "denied", at: Date.now() / 1000, rows: [], error: "sign in again" };
    if (status === 403) return { state: "denied", at: Date.now() / 1000, rows: [],
      error: domain.minimum === "viewer" ? "not permitted for this account" : "requires the " + domain.minimum + " role" };
    if (status === 404) return { state: "error", at: Date.now() / 1000, rows: [], error: "server is no longer configured" };
    if (status === 409) return { state: "unsupported", at: Date.now() / 1000, rows: [],
      error: (body && body.error) || "this server's driver cannot answer this read" };
    return { state: "error", at: Date.now() / 1000, rows: [], error: "read failed" + (status ? " (" + status + ")" : "") };
  }

  // Generation-tracked orchestration. select() bumps the generation and starts every domain
  // fetch; a reply whose generation or server does not match the current selection is dropped
  // before it can touch the view. This is what keeps a slow reply for A out of B's panel.
  function createController(options) {
    const fetchJson = options.fetchJson;
    const controller = { state: { server: null, generation: 0, domains: emptyDomains() },
                         onChange: options.onChange || (() => {}), DOMAINS };
    const state = controller.state;
    async function load(domain, server, generation) {
      let status = 0;
      let body = null;
      try {
        const reply = await fetchJson(domain.route(server));
        status = reply.status;
        body = reply.body;
      } catch (error) {
        status = 0;
      }
      if (generation !== state.generation || server !== state.server) return;  // stale: never render
      state.domains[domain.key] = settle(domain, status, body);
      controller.onChange(state);
    }
    controller.select = function select(server) {
      state.server = server;
      state.generation += 1;
      state.domains = emptyDomains();
      controller.onChange(state);
      if (!server) return;
      const generation = state.generation;
      for (const domain of DOMAINS) load(domain, server, generation);
    };
    return controller;
  }

  // Restricted domain data must disappear the moment the session no longer carries the role —
  // the hub answers 401/403 and settle() replaces rows with the denial state; nothing is kept
  // from the earlier, more privileged read.
  function clearRestricted(state) {
    for (const domain of DOMAINS) {
      if (state.domains[domain.key].state === "denied") state.domains[domain.key].rows = [];
    }
    return state;
  }

  // ---- rendering ---------------------------------------------------------------------------

  function renderSection(document, domain, data) {
    const section = document.createElement("section");
    section.className = "server-info-domain";
    const head = document.createElement("h3");
    head.textContent = domain.title;
    section.appendChild(head);
    if (data.state === "loading") {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Loading…";
      section.appendChild(note);
      return section;
    }
    if (data.state !== "ok" && data.state !== "empty") {
      const note = document.createElement("p");
      note.className = data.state === "denied" ? "muted" : "server-info-error";
      note.textContent = data.error || "unavailable";
      note.setAttribute("role", "status");
      section.appendChild(note);
      return section;
    }
    if (!data.rows.length) {
      const note = document.createElement("p");
      note.className = "muted";
      note.textContent = "Nothing reported.";
      section.appendChild(note);
      return section;
    }
    const list = document.createElement("dl");
    for (const [label, value] of data.rows) {
      const dt = document.createElement("dt");
      dt.textContent = label;
      const dd = document.createElement("dd");
      dd.textContent = value;
      list.appendChild(dt);
      list.appendChild(dd);
    }
    section.appendChild(list);
    return section;
  }

  function ageText(at, now) {
    if (!at) return "";
    const seconds = Math.max(0, Math.round((now || Date.now() / 1000) - at));
    if (seconds < 5) return "just read";
    if (seconds < 90) return seconds + " s ago";
    return Math.round(seconds / 60) + " min ago";
  }

  function mount(document, mountPoint, controller, options) {
    const opts = options || {};
    function draw(state) {
      if (!mountPoint) return;
      if (!state.server) {
        mountPoint.hidden = true;
        return;
      }
      mountPoint.hidden = false;
      const children = [];
      const head = document.createElement("div");
      head.className = "server-info-head";
      const title = document.createElement("h2");
      title.textContent = "Server information";
      head.appendChild(title);
      const refresh = document.createElement("button");
      refresh.className = "btn";
      refresh.type = "button";
      refresh.textContent = "Refresh";
      refresh.setAttribute("aria-label", "Refresh server information");
      refresh.addEventListener("click", () => controller.select(state.server));
      head.appendChild(refresh);
      children.push(head);
      for (const domain of controller.DOMAINS) {
        const section = renderSection(document, domain, state.domains[domain.key]);
        const stamp = ageText(state.domains[domain.key].at);
        if (stamp) {
          const time = document.createElement("p");
          time.className = "server-info-age muted";
          time.textContent = stamp + " from the BMC via the hub";
          section.appendChild(time);
        }
        children.push(section);
      }
      if (typeof mountPoint.replaceChildren === "function") mountPoint.replaceChildren(...children);
      else {
        mountPoint.children = [];
        for (const child of children) mountPoint.appendChild(child);
      }
    }
    controller.onChange = draw;
    draw(controller.state);
    return { draw };
  }

  const exported = { DOMAINS, emptyDomains, rowsFor, settle, createController, clearRestricted, renderSection, mount, ageText };
  if (typeof module === "object" && module.exports) module.exports = exported;
  root.kvmServerInfo = exported;

  // Live wiring on the servers page: the panel follows the shared focus event, and an initial
  // hash focus is picked up on load. fetch errors and non-JSON replies are a failed read,
  // never a crash of the page.
  if (typeof document === "object" && document && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", () => {
      const mountPoint = document.getElementById("server-info-panel");
      if (!mountPoint) return;
      async function fetchJson(path) {
        try {
          const response = await root.fetch("/hub/api/" + path, { headers: { Accept: "application/json" } });
          let body = null;
          try { body = await response.json(); } catch (error) { body = null; }
          return { status: response.status, body };
        } catch (error) {
          return { status: 0, body: null };
        }
      }
      const controller = createController({ fetchJson });
      mount(document, mountPoint, controller);
      document.addEventListener("servers:focus", (event) => {
        controller.select((event.detail && event.detail.server) || null);
      });
      if (root.kvmServerFocus) controller.select(root.kvmServerFocus);
    });
  }
})(typeof window === "object" ? window : globalThis);
