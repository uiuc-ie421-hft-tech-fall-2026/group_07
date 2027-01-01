// Boot tab: the hub's iSCSI LUNs (GET/POST /api/iscsi/luns, DELETE /api/iscsi/luns/<name>).
// Any signed-in user sees them; only an admin creates or deletes one.

const LUN_NAME = /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$/;

function formatLunBytes(bytes) {
  if (typeof bytes !== "number" || !Number.isFinite(bytes)) return "?";
  const gib = bytes / (1024 ** 3);
  return gib >= 1 ? `${gib.toFixed(gib >= 10 ? 0 : 1)} GiB` : `${Math.round(bytes / (1024 ** 2))} MiB`;
}

function iscsiSummary(state) {
  if (!state || typeof state !== "object") return { text: "Unavailable", tone: "unknown" };
  if (!state.configured) return { text: "Not configured", tone: "unknown" };
  if (!state.daemonRunning) return { text: "tgt stopped", tone: "fault" };
  const count = Array.isArray(state.luns) ? state.luns.length : 0;
  return { text: `${count} LUN${count === 1 ? "" : "s"}`, tone: "ok" };
}

// One row per LUN: its name, what it holds, who is connected, and whether it can be deleted now.
function lunRows(state) {
  if (!Array.isArray(state?.luns)) return [];
  return state.luns.map((lun) => {
    const sessions = Number(lun.sessions) || 0;
    const parts = [`${formatLunBytes(lun.size)}, ${formatLunBytes(lun.allocated)} written`];
    const open = sessions ? `${sessions} session${sessions === 1 ? "" : "s"} open` : "";
    // A target under another name (an earlier ISCSI_IQN_BASE) still serves this LUN's file.
    const others = Array.isArray(lun.servedAs) ? lun.servedAs.join(", ") : "";
    if (others) parts.push(`${lun.exported ? "also" : "still"} served as ${others}`, ...(open ? [open] : []));
    else parts.push(!lun.exported ? "not exported" : open || "idle");
    return {
      name: String(lun.name || ""),
      detail: parts.join(" · "),
      target: String(lun.target || ""),
      tone: !lun.exported || others ? "warn" : sessions ? "ok" : "unknown",
      deletable: sessions === 0,
    };
  });
}

// "" when the form can be sent, otherwise what to fix.
function validateLunForm(name, sizeMiB, maxLunBytes) {
  if (!LUN_NAME.test(name)) return "Name the LUN with up to 32 lowercase letters, digits and inner hyphens.";
  if (!Number.isInteger(sizeMiB) || sizeMiB < 16) return "Give a size of at least 16 MiB.";
  if (typeof maxLunBytes === "number" && sizeMiB * 1024 * 1024 > maxLunBytes) {
    return `The largest LUN allowed is ${formatLunBytes(maxLunBytes)} (ISCSI_MAX_LUN_BYTES).`;
  }
  return "";
}

function describeIscsiError(status, payload) {
  const message = payload && typeof payload.message === "string" ? payload.message : "";
  if (status === 403 && payload?.error === "forbidden") return "Only an admin can create or delete LUNs.";
  return message || `Request failed (HTTP ${status}).`;
}

if (typeof document !== "undefined") document.addEventListener("DOMContentLoaded", () => {
  const badge = document.getElementById("iscsi-status");
  const note = document.getElementById("iscsi-details");
  const list = document.getElementById("iscsi-lun-list");
  const form = document.getElementById("iscsi-create-form");
  const message = document.getElementById("iscsi-message");
  if (!badge || !list || !form) return;

  let state = null;
  let role = null;
  let busy = false;

  function report(text, tone) {
    if (!message) return;
    message.textContent = text;
    message.dataset.tone = tone;
  }

  async function call(path, method, body) {
    const response = await fetch(path, {
      method, credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    let payload = null;
    try { payload = await response.json(); } catch (error) { payload = null; }
    if (!response.ok) throw new Error(describeIscsiError(response.status, payload));
    return payload;
  }

  function confirmDelete(name) {
    const dialog = document.getElementById("confirm-dialog");
    const body = "The LUN's file and everything written to it are deleted, and boot entries for it are removed.";
    if (!dialog || typeof dialog.showModal !== "function") {
      return Promise.resolve(prompt(`Delete LUN ${name}?\n\n${body}\n\nType ${name} to continue.`) === name);
    }
    const accept = document.getElementById("confirm-accept");
    const cancel = document.getElementById("confirm-cancel");
    const field = document.getElementById("confirm-text-field");
    const input = document.getElementById("confirm-text");
    document.getElementById("confirm-title").textContent = `Delete LUN ${name}?`;
    document.getElementById("confirm-body").textContent = body;
    document.getElementById("confirm-text-label").textContent = `Type ${name} to continue`;
    accept.textContent = "Delete LUN";
    dialog.dataset.danger = "true";
    field.hidden = false;
    input.value = "";
    accept.disabled = true;
    return new Promise((resolve) => {
      const onInput = () => { accept.disabled = input.value.trim() !== name; };
      const onCancel = () => dialog.close("cancel");
      const onClose = () => {
        input.removeEventListener("input", onInput);
        cancel.removeEventListener("click", onCancel);
        dialog.removeEventListener("close", onClose);
        resolve(dialog.returnValue === "accept" && input.value.trim() === name);
      };
      input.addEventListener("input", onInput);
      cancel.addEventListener("click", onCancel);
      dialog.addEventListener("close", onClose);
      dialog.returnValue = "";
      dialog.showModal();
      input.focus();
    });
  }

  function render() {
    const summary = iscsiSummary(state);
    badge.textContent = summary.text;
    badge.dataset.tone = summary.tone;
    if (note) {
      note.textContent = !state ? "Checking iSCSI LUNs…"
        : !state.configured ? `${state.reason || "iSCSI is not configured"}. See docs/ISCSI.md.`
        : `Targets ${(state.allowedInitiators || []).join(", ") || "none"} may connect to ${state.portal || "the boot address"}.`;
    }
    const admin = role === "admin";
    for (const control of form.querySelectorAll ? form.querySelectorAll("input, button") : []) {
      control.disabled = busy || !admin || !state?.configured;
    }
    list.replaceChildren();
    for (const row of lunRows(state)) {
      const item = document.createElement("li");
      item.className = "media-item";
      item.dataset.tone = row.tone;
      const title = document.createElement("span");
      title.className = "record-title";
      title.textContent = row.name;
      const detail = document.createElement("span");
      detail.className = "record-meta";
      detail.textContent = row.detail;
      const target = document.createElement("code");
      target.className = "record-meta";
      target.textContent = row.target;
      item.append(title, detail, target);
      if (admin) {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "btn-text btn-danger-text";
        remove.textContent = "Delete";
        remove.disabled = busy || !row.deletable;
        remove.title = row.deletable ? "" : "A target is connected to this LUN.";
        remove.addEventListener("click", () => removeLun(row.name));
        item.appendChild(remove);
      }
      list.appendChild(item);
    }
    if (state?.configured && !list.children.length) {
      const empty = document.createElement("li");
      empty.className = "media-item";
      empty.textContent = "No LUNs yet.";
      list.appendChild(empty);
    }
  }

  async function refresh() {
    if (busy) return;
    try {
      state = await call("/api/iscsi/luns", "GET");
    } catch (error) {
      state = null;
      report(`Could not list LUNs: ${error.message}`, "fault");
    }
    render();
  }

  async function run(label, work) {
    busy = true;
    render();
    report(`${label}…`, "unknown");
    try {
      report(await work(), "ok");
    } catch (error) {
      report(error.message, "fault");
    } finally {
      busy = false;
      await refresh();
      // The boot catalog may have gained or lost an entry.
      const bootRefresh = document.getElementById("refresh-boot-images");
      if (typeof bootRefresh?.click === "function") bootRefresh.click();
    }
  }

  async function removeLun(name) {
    if (busy || !(await confirmDelete(name))) return;
    await run(`Deleting ${name}`, async () => {
      const grant = await call("/api/auth/confirm", "POST", { action: "iscsi_lun_delete" });
      if (!grant || typeof grant.confirm_token !== "string") throw new Error("The server did not issue a confirmation.");
      const result = await call(`/api/iscsi/luns/${encodeURIComponent(name)}`, "DELETE", { confirm_token: grant.confirm_token });
      const removed = Array.isArray(result?.removedImages) ? result.removedImages.length : 0;
      return `Deleted ${name}${removed ? ` and ${removed} boot entr${removed === 1 ? "y" : "ies"}` : ""}.`;
    });
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = String(form.elements?.name?.value || "").trim();
    const sizeMiB = Number(form.elements?.sizeMiB?.value);
    const bootEntry = Boolean(form.elements?.bootEntry?.checked);
    const problem = validateLunForm(name, sizeMiB, state?.maxLunBytes);
    if (problem) { report(problem, "fault"); return; }
    await run(`Creating ${name}`, async () => {
      const result = await call("/api/iscsi/luns", "POST", { name, sizeMiB, bootEntry });
      if (result?.bootEntryError) return `Created ${name}, but its boot entry was not added: ${result.bootEntryError}`;
      return `Created ${name}${result?.image ? " and added it to the boot menu" : ""}.`;
    });
  });

  document.addEventListener("console:status", (event) => {
    const next = event.detail?.me?.role || null;
    if (next !== role) { role = next; render(); }
  });
  refresh();
  // The LUN list sits in the Boot tab: poll only while that tab is on screen (poll.js).
  const poll = typeof kvmPoll !== "undefined" ? kvmPoll : null;
  if (poll) poll.every(15000, refresh, { when: () => poll.panelShown("boot"), wakeOn: ["console:tab", "rack:view"] });
  else setInterval(() => { if (!document.hidden) refresh(); }, 15000);
});
