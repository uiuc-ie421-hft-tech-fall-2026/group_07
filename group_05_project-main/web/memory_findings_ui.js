document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("memory-finding-form");
  const status = document.getElementById("memory-finding-status");
  const latest = document.getElementById("memory-finding-latest");
  if (!form || !status || !latest) return;

  async function loadLatest() {
    try {
      const response = await fetch("/api/diagnostics/memory/latest", { credentials: "same-origin" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const finding = await response.json();
      if (!finding) {
        latest.textContent = "Latest finding: none recorded.";
        return;
      }
      const source = Array.isArray(finding.evidence) && finding.evidence.length
        ? finding.evidence[0] : "source unavailable";
      latest.textContent = `Latest: ${finding.machine_id || "unknown target"} · ${finding.slot_label || "unknown slot"} · ${source}`;
    } catch (error) {
      latest.textContent = `Latest finding unavailable: ${error.message}`;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const machine = form.elements.machine_id.value.trim();
    const slot = form.elements.slot_label.value.trim();
    const evidence = form.elements.evidence.value.trim();
    const confidenceText = form.elements.confidence.value.trim();
    const confidence = Number(confidenceText);
    if (!machine || !slot || !evidence || !confidenceText || !Number.isFinite(confidence) || confidence < 0 || confidence > 1) {
      status.textContent = "Enter a target, slot, evidence source, and confidence from 0 to 1.";
      return;
    }
    const button = form.querySelector("button[type=submit]");
    if (button) button.disabled = true;
    status.textContent = "Recording finding…";
    try {
      const response = await fetch("/api/diagnostics/memory", {
        method: "POST", credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ machine_id: machine, slot_label: slot,
                               evidence: [evidence], actionable: [], confidence }),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      status.textContent = "Finding recorded as supplied evidence. Review it in the report.";
      form.reset();
      await loadLatest();
    } catch (error) {
      status.textContent = `Could not record finding: ${error.message}`;
    } finally {
      if (button) button.disabled = false;
    }
  });

  loadLatest();
});
