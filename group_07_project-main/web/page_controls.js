// Small controls shared by the Servers page scripts (servers.js, routine.js, screen_read.js):
// - long list items cut to two lines with an ellipsis, shown in full on a click (or Enter or Space)
//   and cut again on a second one; items that fit stay plain text;
// - buttons whose label changes but whose width does not: every label sits in the same grid cell
//   and only the current one is visible, so the button keeps the width of its longest label.
(function (root) {
  "use strict";

  const CLAMP = "clamp-text";
  // Open items by list key and text, so a list redrawn by the next poll keeps them open.
  const expanded = new Set();
  let pending = false;

  function setOpen(node, open) {
    node.setAttribute("role", "button");
    node.setAttribute("tabindex", "0");
    node.setAttribute("aria-expanded", String(open));
  }

  // A drag that selects text inside the item is not a click to open or close it.
  function selecting(node) {
    const selection = typeof root.getSelection === "function" ? root.getSelection() : null;
    if (!selection || selection.isCollapsed || !String(selection)) return false;
    return typeof node.contains !== "function" || node.contains(selection.anchorNode);
  }

  function toggle(node, id) {
    if (node.getAttribute("role") !== "button") return;
    const open = node.getAttribute("aria-expanded") !== "true";
    node.setAttribute("aria-expanded", String(open));
    if (open) expanded.add(id); else expanded.delete(id);
  }

  // Marks the item expandable when its text is cut off, and plain when it fits. An open item stays open.
  function measure(node) {
    if (node.getAttribute("aria-expanded") === "true") return;
    if ((node.scrollHeight || 0) > (node.clientHeight || 0) + 1) {
      setOpen(node, false);
    } else {
      ["role", "tabindex", "aria-expanded"].forEach((name) => node.removeAttribute(name));
    }
  }

  function measureAll() {
    pending = false;
    if (typeof document === "undefined" || !document.querySelectorAll) return;
    Array.from(document.querySelectorAll("." + CLAMP)).forEach(measure);
  }

  // Measures after the browser lays the new items out (they may still be detached or hidden now).
  function schedule() {
    if (pending || typeof root.requestAnimationFrame !== "function") return;
    pending = true;
    root.requestAnimationFrame(measureAll);
  }

  function clampText(text, key) {
    const node = document.createElement("span");
    node.className = CLAMP;
    node.textContent = String(text);
    const id = (key || "") + "\n" + node.textContent;
    if (expanded.has(id)) setOpen(node, true);
    node.addEventListener("click", () => {
      if (!selecting(node)) toggle(node, id);
    });
    node.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && node.getAttribute("role") === "button") {
        event.preventDefault();
        toggle(node, id);
      }
    });
    return node;
  }

  // Replaces the list's items with one per line, each cut to two lines until opened. `options.key`
  // names the list (open items are remembered per key); `options.decorate(item, index)` sets an
  // item's own attributes. The list is hidden when there are no lines.
  function clampList(list, lines, options) {
    const opts = options || {};
    list.replaceChildren(...(lines || []).map((line, index) => {
      const item = document.createElement("li");
      if (opts.decorate) opts.decorate(item, index);
      item.appendChild(clampText(line, opts.key));
      return item;
    }));
    list.hidden = !list.children.length;
    schedule();
    return list;
  }

  // Shows labels[current] on the button. Every label stays in the button, stacked in one grid cell
  // (.btn-stack in the page's CSS), so the button is as wide as its longest label in every state.
  function setLabel(button, labels, current) {
    const keys = Object.keys(labels);
    if (!/(^|\s)btn-stack(\s|$)/.test(button.className || "")) button.className = ((button.className || "") + " btn-stack").trim();
    let spans = Array.from(button.children || []).filter((child) => child.dataset && child.dataset.label);
    if (spans.map((span) => span.dataset.label).join("\n") !== keys.join("\n")) {
      spans = keys.map((key) => {
        const span = document.createElement("span");
        span.dataset.label = key;
        return span;
      });
      button.replaceChildren(...spans);
    }
    spans.forEach((span) => {
      const key = span.dataset.label;
      const on = key === current;
      span.textContent = labels[key];
      span.className = on ? "btn-label is-current" : "btn-label";
      if (on) span.removeAttribute("aria-hidden"); else span.setAttribute("aria-hidden", "true");
    });
  }

  // The label a stacked button shows now (for tests and scripts that read it back).
  function currentLabel(button) {
    const span = Array.from(button.children || []).find((child) => /(^|\s)is-current(\s|$)/.test(child.className || ""));
    return span ? span.textContent : button.textContent;
  }

  const api = { clampList, clampText, measure, measureAll, setLabel, currentLabel, CLAMP };
  root.kvmControls = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof root.addEventListener === "function") root.addEventListener("resize", schedule);
})(typeof window !== "undefined" ? window : globalThis);
