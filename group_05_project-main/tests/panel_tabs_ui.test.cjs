const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../web/panel_tabs.js"), "utf8");

function node(key, value) {
  const attributes = new Map();
  return {
    dataset: { [key]: value }, hidden: false, listeners: {}, focused: false,
    setAttribute(name, data) { attributes.set(name, data); },
    removeAttribute(name) { attributes.delete(name); },
    getAttribute(name) { return attributes.get(name); },
    addEventListener(name, callback) { this.listeners[name] = callback; },
    focus() { this.focused = true; },
  };
}

test("dashboard tabs show one view and support keyboard navigation", () => {
  const names = ["control", "boot", "media", "activity"];
  const buttons = names.map((name) => node("tabButton", name));
  const panels = names.map((name) => node("panelTab", name));
  let ready;
  const document = {
    querySelectorAll: (selector) => selector === "[data-tab-button]" ? buttons : panels,
    addEventListener: (_event, callback) => { ready = callback; },
  };
  vm.runInNewContext(script, { document });
  ready();
  assert.deepEqual(panels.map((panel) => panel.hidden), [false, true, true, true]);
  buttons[1].listeners.click();
  assert.deepEqual(panels.map((panel) => panel.hidden), [true, false, true, true]);
  assert.equal(buttons[1].getAttribute("aria-current"), "page");
  buttons[1].listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.deepEqual(panels.map((panel) => panel.hidden), [true, true, false, true]);
  assert.equal(buttons[2].focused, true);
});

test("keyboard navigation skips a capability-hidden monitoring view", () => {
  const names = ["control", "boot", "media", "monitoring", "activity"];
  const buttons = names.map((name) => node("tabButton", name));
  const panels = names.map((name) => node("panelTab", name));
  buttons[3].hidden = true;
  let ready;
  vm.runInNewContext(script, { document: {
    querySelectorAll: (selector) => selector === "[data-tab-button]" ? buttons : panels,
    addEventListener: (_event, handler) => { ready = handler; },
  } });
  ready();
  buttons[2].listeners.keydown({ key: "ArrowRight", preventDefault() {} });
  assert.equal(panels[4].hidden, false);
  assert.equal(panels[3].hidden, true);
});
