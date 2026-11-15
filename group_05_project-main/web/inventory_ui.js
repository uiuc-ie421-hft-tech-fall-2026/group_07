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
      for (const machine of machines) {
        const item = document.createElement("li");
        const product = machine?.system?.product || machine?.board?.name || "Unknown model";
        item.textContent = `${machine?.machine_id || "Unknown target"} · ${product} · observed ${machine?.observed_at || "time unavailable"}`;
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
    } catch (error) {
      status.textContent = `Could not import inventory: ${error.message}`;
    } finally {
      if (button) button.disabled = false;
    }
  });

  loadInventory();
});
