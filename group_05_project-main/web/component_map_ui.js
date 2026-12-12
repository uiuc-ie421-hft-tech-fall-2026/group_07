// Read a reviewed FRU map and compare it with recorded findings by exact IDs.
document.addEventListener("DOMContentLoaded", () => {
  const machine = document.getElementById("component-map-machine");
  const load = document.getElementById("component-map-load");
  const status = document.getElementById("component-map-status");
  const list = document.getElementById("component-map-list");
  if (!machine || !load || !status || !list) return;

  function matches(fru, finding) {
    if (!finding || finding.resolved || finding.machine_id !== machine.value.trim()) return false;
    const slot = typeof fru.slot_label === "string" && fru.slot_label &&
      typeof finding.slot_label === "string" && finding.slot_label;
    const locator = typeof fru.source_locator === "string" && fru.source_locator &&
      typeof finding.locator === "string" && finding.locator;
    return (slot || locator) && (!slot || fru.slot_label === finding.slot_label) &&
      (!locator || fru.source_locator === finding.locator);
  }

  load.addEventListener("click", async () => {
    const id = machine.value.trim();
    list.replaceChildren();
    if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(id)) {
      status.textContent = "Enter a target ID using lowercase letters, numbers, hyphens, or underscores.";
      return;
    }
    load.disabled = true;
    status.textContent = "Reading reviewed component map…";
    try {
      const response = await fetch(`/api/component-map/${encodeURIComponent(id)}`, { credentials: "same-origin" });
      if (response.status === 404) {
        status.textContent = `No reviewed component map for ${id}. Physical FRU locations are unverified.`;
        return;
      }
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const map = await response.json();
      const findingsResponse = await fetch("/api/diagnostics/memory/history", { credentials: "same-origin" });
      if (!findingsResponse.ok) throw new Error(`Findings HTTP ${findingsResponse.status}`);
      const findings = (await findingsResponse.json()).findings || [];
      status.textContent = `${map.model} · reviewed source: ${map.reviewed_source}. ` +
        "Highlights are recorded findings, not proof of a failed physical part.";
      for (const fru of map.frus || []) {
        const item = document.createElement("li");
        const flagged = Array.isArray(findings) && findings.some((finding) => matches(fru, finding));
        item.dataset.tone = flagged ? "fault" : "unknown";
        item.textContent = `${fru.label}${fru.slot_label ? ` · ${fru.slot_label}` : ""}` +
          `${fru.source_locator ? ` · ${fru.source_locator}` : ""}` +
          (flagged ? " · Open finding" : " · No matching open finding");
        list.appendChild(item);
      }
    } catch (error) {
      status.textContent = `Component map unavailable: ${error.message}`;
      list.replaceChildren();
    } finally {
      load.disabled = false;
    }
  });
});
