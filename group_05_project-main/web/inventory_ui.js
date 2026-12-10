document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("inventory-import-form");
  const status = document.getElementById("inventory-status");
  const list = document.getElementById("inventory-machines");
  if (!form || !status || !list) return;

  async function loadInventory() {
    try {
      const response = await fetch("/api/inventory", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      list.replaceChildren();
      const machines = Array.isArray(data?.machines) ? data.machines : [];
      let linked = [];
      if (machines.length) {
        try {
          const servers = await fetch("/hub/api/servers", { credentials: "same-origin" });
          if (servers.ok) linked = (await servers.json()).servers || [];
        } catch { /* DMI records still render if the hub is unavailable. */ }
      }
      for (const machine of machines) {
        const item = document.createElement("li");
        const product = machine?.system?.product || machine?.board?.name || "Unknown model";
        const heading = document.createElement("span");
        heading.className = "record-title";
        heading.textContent = `${machine?.machine_id || "Unknown target"} · ${product}`;
        const meta = document.createElement("span");
        meta.className = "record-meta";
        meta.textContent = `observed ${machine?.observed_at || "time unavailable"}` +
          (machine?.recorded_by ? ` · imported by ${machine.recorded_by}` : "") +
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
        for (const server of linked.filter((entry) => entry.inventory_id === machine.machine_id)) {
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
                ([label, field]) => `${label.replaceAll("_", " ")}: ${field.value} (${field.source})` +
                  (field.conflict ? `; conflict with BMC: ${field.bmc}` : ""));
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
