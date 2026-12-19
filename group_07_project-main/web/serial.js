// One bounded SOL request at a time. Opening the panel never connects or takes over a session.
(function (root) {
  "use strict";
  const el = id => document.getElementById(id);
  const input = el("serial-input"), key = el("serial-key"), status = el("serial-status");
  const buttons = ["serial-read", "serial-send-key", "serial-send-text"].map(el);
  let target = null, role = "viewer";
  const keys = ["enter", "esc", "tab", "backspace", "up", "down", "left", "right", "home", "end",
    "pageup", "pagedown", "insert", "delete", "space", "ctrl-c", "ami-f2", "ami-del",
    ...Array.from({ length: 12 }, (_, i) => "f" + (i + 1))];
  for (const value of keys) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value.toUpperCase();
    key.appendChild(option);
  }

  function permissions() {
    el("serial-controls").hidden = !target || !["operator", "admin"].includes(role) ||
      !["control", "full"].includes(target.access);
  }

  function select(server) {
    if (target?.name === server?.name && target?.host === server?.host && target?.access === server?.access &&
        JSON.stringify(target?.endpoint) === JSON.stringify(server?.endpoint)) return;
    target = server?.endpoint ? { name: server.name, host: server.host, access: server.access,
      endpoint: server.endpoint } : null;
    el("serial-panel").open = false;
    input.value = "";
    key.value = "enter";
    status.textContent = "";
    el("serial-screen").textContent = el("serial-log").textContent = "";
    el("serial-screen").hidden = el("serial-history").hidden = true;
    el("serial-history").open = false;
    buttons.forEach(button => { button.disabled = !target; });
    permissions();
  }

  async function request(body) {
    const current = target;
    if (!current || buttons[0].disabled) return;
    if (Object.keys(body).length && (el("serial-controls").hidden ||
        !root.confirm("Send " + (body.key || "text") + " to " + current.name + " (" + current.host + ", IPMI port " + current.endpoint.ipmi_port + ")?"))) return;
    if (current !== target) return;
    buttons.forEach(button => { button.disabled = true; });
    status.textContent = "Checking " + current.name + "…";
    el("serial-screen").hidden = el("serial-history").hidden = true;
    try {
      if (Object.keys(body).length) {
        const session = await fetch("/api/auth/me", { credentials: "same-origin" });
        const user = session.ok ? await session.json() : {};
        if (current !== target) return;
        role = user.role || "viewer";
        permissions();
        if (el("serial-controls").hidden) {
          status.textContent = "Operator role required";
          return;
        }
      }
      status.textContent = "Waiting for " + current.name + "…";
      if (body.text) input.value = "";
      const response = await fetch("/hub/api/bmc/" + encodeURIComponent(current.name) + "/serial", {
        method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host: current.host, endpoint: current.endpoint, ...body })
      });
      const data = await response.json();
      if (current !== target) return;
      if (!response.ok) throw new Error(data.error || "Serial request failed");
      el("serial-screen").textContent = data.screen || "No screen output. Check serial redirection.";
      el("serial-screen").hidden = false;
      el("serial-log").textContent = data.text || "";
      el("serial-history").hidden = !data.text;
      status.textContent = "Captured at " + new Date().toLocaleTimeString() + (data.truncated ? " · truncated" : "");
    } catch (error) {
      if (current === target) status.textContent = error.message;
    } finally {
      if (current === target) buttons.forEach(button => { button.disabled = false; });
    }
  }

  buttons[0].addEventListener("click", () => request({}));
  buttons[1].addEventListener("click", () => request({ key: key.value }));
  buttons[2].addEventListener("click", () => input.value && request({ text: input.value }));
  root.serialPanel = { select };
  fetch("/api/auth/me", { credentials: "same-origin" }).then(response => response.ok ? response.json() : {})
    .then(user => { role = user.role; permissions(); }).catch(() => {});
})(window);
