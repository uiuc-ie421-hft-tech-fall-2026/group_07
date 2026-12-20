document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("inventory-import-form");
  const status = document.getElementById("inventory-status");
  const list = document.getElementById("inventory-machines");
  const bmcList = document.getElementById("inventory-bmc");
  if (!form || !status || !list) return;

  async function loadInventory() {
    try {
      const response = await fetch("/api/inventory", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      list.replaceChildren();
      const machines = Array.isArray(data?.machines) ? data.machines : [];
      let linked = [];
      if (machines.length || bmcList) {
        try {
          const servers = await fetch("/hub/api/servers", { credentials: "same-origin" });
          if (servers.ok) linked = (await servers.json()).servers || [];
        } catch { /* DMI records still render if the hub is unavailable. */ }
      }
      const inventoryOwners = new Map();
      for (const server of linked) {
        if (!server.inventory_id) continue;
        const owners = inventoryOwners.get(server.inventory_id) || [];
        owners.push(server.name);
        inventoryOwners.set(server.inventory_id, owners);
      }
      const duplicateInventoryIds = new Set([...inventoryOwners.entries()]
        .filter(([, owners]) => owners.length > 1).map(([machineId]) => machineId));
      for (const machine of machines) {
        const item = document.createElement("li");
        const product = machine?.system?.product || machine?.board?.name || "Unknown model";
        const heading = document.createElement("span");
        heading.className = "record-title";
        heading.textContent = `${machine?.machine_id || "Unknown target"} · ${product}`;
        const meta = document.createElement("span");
        meta.className = "record-meta";
        meta.textContent = `observed ${machine?.observed_at || "time unavailable"}` +
          (machine?.recorded_at ? ` · recorded ${machine.recorded_at}` : "") +
          (machine?.transport === "rescue_iscsi" ? " · iSCSI transfer" :
            machine?.transport === "rescue_nfs" || machine?.recorded_by === "rescue_nfs" ? " · NFS" :
            machine?.recorded_by ? ` · imported by ${machine.recorded_by}` : "") +
          (machine?.status && machine.status !== "observed" ? ` · ${machine.status}` : "");
        const fields = document.createElement("dl");
        fields.className = "record-fields";
        const rows = [
          ["Vendor", machine?.system?.vendor], ["Serial", machine?.system?.serial],
          ["UUID", machine?.system?.uuid],
          ["Board", [machine?.board?.vendor, machine?.board?.name].filter(Boolean).join(" ")],
          ["Board serial", machine?.board?.serial], ["BIOS", machine?.bios?.version],
        ];
        for (const [label, value] of rows) {
          if (typeof value !== "string" || !value) continue;
          const term = document.createElement("dt");
          term.textContent = label;
          const data = document.createElement("dd");
          data.textContent = value;
          fields.append(term, data);
        }
        item.append(heading, meta, fields);
        const boundServers = linked.filter((entry) => entry.inventory_id === machine.machine_id);
        if (boundServers.length > 1 || duplicateInventoryIds.has(machine.machine_id)) {
          const warning = document.createElement("p");
          warning.className = "record-meta";
          const owners = boundServers.map((server) => server.name).join(", ");
          warning.textContent = `inventory_id ${machine.machine_id} is configured on multiple BMC targets` +
            (owners ? ` (${owners})` : "") +
            ". Inventory evidence is unresolved until exactly one explicit server link remains.";
          item.append(warning);
        } else if (boundServers.length === 1) {
          const server = boundServers[0];
          const compare = document.createElement("button");
          compare.type = "button";
          compare.className = "btn btn-quiet";
          compare.textContent = `Compare with BMC ${server.name}`;
          const comparison = document.createElement("p");
          comparison.className = "record-meta";
          compare.addEventListener("click", async () => {
            compare.disabled = true;
            comparison.textContent = "Reading BMC inventory…";
            try {
              const reply = await fetch(`/hub/api/inventory/merged/${encodeURIComponent(server.name)}`,
                { credentials: "same-origin" });
              if (!reply.ok) throw new Error(`HTTP ${reply.status}`);
              const merged = await reply.json();
              const lines = Object.entries(merged.fields || {}).filter(([, field]) => field.value).map(
                ([label, field]) => {
                  const provenance = merged.field_provenance?.[label] || {};
                  const times = [];
                  if (provenance.dmi?.observed_at) times.push(`DMI observed ${provenance.dmi.observed_at}`);
                  if (provenance.dmi?.recorded_at) times.push(`DMI recorded ${provenance.dmi.recorded_at}`);
                  if (provenance.bmc?.observed_at) times.push(`BMC observed ${provenance.bmc.observed_at}`);
                  return `${label.replaceAll("_", " ")}: ${field.value} (${field.source})` +
                    (field.conflict ? `; conflict with BMC: ${field.bmc}` : "") +
                    (times.length ? ` [${times.join("; ")}]` : "");
                });
              comparison.textContent = lines.join(" · ") || "No comparable identity fields returned.";
            } catch (error) {
              comparison.textContent = `BMC comparison unavailable: ${error.message}`;
            } finally {
              compare.disabled = false;
            }
          });
          item.append(compare, comparison);
        }
        list.appendChild(item);
      }
      if (!machines.length) {
        const item = document.createElement("li");
        item.textContent = "No reviewed inventory snapshots recorded.";
        list.appendChild(item);
      }
      if (bmcList) {
        bmcList.replaceChildren();
        for (const server of linked) {
          const item = document.createElement("li");
          const button = document.createElement("button");
          button.type = "button";
          button.className = "btn btn-quiet";
          button.textContent = `Read ${server.name} BMC inventory`;
          const result = document.createElement("dl");
          result.className = "record-fields";
          button.addEventListener("click", async () => {
            button.disabled = true;
            result.replaceChildren();
            try {
              const response = await fetch(`/hub/api/inventory/bmc/${encodeURIComponent(server.name)}`,
                { credentials: "same-origin" });
              if (!response.ok) throw new Error(`HTTP ${response.status}`);
              const data = await response.json();
              const rows = [["BMC firmware", data?.bmc?.firmware],
                ...Object.entries(data?.fru || {})];
              for (const [label, value] of rows) {
                if (typeof value !== "string" || !value) continue;
                const term = document.createElement("dt");
                term.textContent = label;
                const detail = document.createElement("dd");
                detail.textContent = value;
                result.append(term, detail);
              }
              if (!result.children.length) result.textContent = "No BMC identity fields returned.";
            } catch (error) {
              result.textContent = `BMC inventory unavailable: ${error.message}`;
            } finally {
              button.disabled = false;
            }
          });
          item.append(button, result);
          if (server.inventory_id && duplicateInventoryIds.has(server.inventory_id)) {
            const warning = document.createElement("p");
            warning.className = "record-meta";
            warning.textContent = `inventory_id ${server.inventory_id} is duplicated across BMC targets; ` +
              "rescue-inventory evidence stays inactive until the explicit binding is unique.";
            item.append(warning);
          }
          if (!server.inventory_id) {
            const review = document.createElement("button");
            review.type = "button";
            review.className = "btn btn-quiet";
            review.textContent = `Review rescue matches for ${server.name}`;
            const candidates = document.createElement("ul");
            candidates.className = "record-fields";
            review.addEventListener("click", async () => {
              review.disabled = true;
              candidates.replaceChildren();
              try {
                const response = await fetch(`/hub/api/inventory/candidates/${encodeURIComponent(server.name)}`,
                  { credentials: "same-origin" });
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                const data = await response.json();
                if (!data.candidates?.length) {
                  const line = document.createElement("li");
                  line.textContent = "No reviewed rescue snapshots to compare.";
                  candidates.append(line);
                }
                for (const candidate of data.candidates || []) {
                  const line = document.createElement("li");
                  const evidence = Object.entries(candidate.fields || {}).map(([field, values]) => {
                    const provenance = candidate.field_provenance?.[field] || {};
                    const times = [];
                    if (provenance.dmi?.observed_at) times.push(`DMI observed ${provenance.dmi.observed_at}`);
                    if (provenance.dmi?.recorded_at) times.push(`DMI recorded ${provenance.dmi.recorded_at}`);
                    return `${field.replaceAll("_", " ")}: DMI ${values.dmi}, BMC ${values.bmc}` +
                      (values.conflict ? " (conflict)" : " (match)") +
                      (times.length ? ` [${times.join("; ")}]` : "");
                  });
                  const notices = [];
                  if (candidate.status === "ambiguous" || candidate.duplicate_identity?.length) {
                    notices.push("another snapshot claims the same unique identity");
                  }
                  if (candidate.status === "unresolved") {
                    notices.push("records with this machine ID disagree");
                  } else if (candidate.duplicate_id) {
                    notices.push("duplicate records for this ID were consistent; the newest timestamp was used");
                  }
                  const times = [];
                  if (candidate.observed_at) times.push(`snapshot observed ${candidate.observed_at}`);
                  if (candidate.recorded_at) times.push(`snapshot recorded ${candidate.recorded_at}`);
                  line.textContent = `${candidate.machine_id}: ${candidate.status}. ` +
                    (evidence.join("; ") || "No comparable identity fields.") +
                    (times.length ? ` ${times.join("; ")}.` : "") +
                    (notices.length ? ` ${notices.join("; ")}.` : "") +
                    " No automatic link was made; review identity before setting inventory_id in protected BMC configuration.";
                  candidates.append(line);
                }
              } catch (error) {
                const line = document.createElement("li");
                line.textContent = `Rescue comparison unavailable: ${error.message}`;
                candidates.append(line);
              } finally {
                review.disabled = false;
              }
            });
            item.append(review, candidates);
          }
          bmcList.appendChild(item);
        }
        if (!linked.length) {
          const item = document.createElement("li");
          item.textContent = "No BMC targets available.";
          bmcList.appendChild(item);
        }
      }
    } catch (error) {
      list.replaceChildren();
      status.textContent = `Inventory unavailable: ${error.message}`;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    let snapshot;
    try {
      snapshot = JSON.parse(form.elements.snapshot.value);
      if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot) ||
          snapshot.source !== "linux_dmi" || typeof snapshot.machine_id !== "string") {
        throw new Error("Expected rescue-inventory JSON with a target ID");
      }
    } catch (error) {
      status.textContent = `Invalid snapshot: ${error.message}`;
      return;
    }
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    status.textContent = "Importing reviewed snapshot…";
    try {
      const response = await fetch("/api/inventory/manual", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(snapshot),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      status.textContent = "Inventory snapshot recorded. Confirm identity against the physical machine.";
      form.reset();
      await loadInventory();
      document.dispatchEvent(new CustomEvent("console:refresh"));
    } catch (error) {
      status.textContent = `Could not import inventory: ${error.message}`;
    } finally {
      if (button) button.disabled = false;
    }
  });

  loadInventory();
});
