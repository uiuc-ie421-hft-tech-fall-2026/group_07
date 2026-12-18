// Minimal DOM stand-ins shared by the console UI tests. They record what a
// script renders so tests can assert on text without a browser.

function element(tag = "div") {
  return {
    tag, textContent: "", className: "", children: [], dataset: {}, listeners: {},
    hidden: false, disabled: false, value: "", title: "", style: {},
    append(...items) { this.children.push(...items); },
    appendChild(item) { this.children.push(item); return item; },
    replaceChildren(...items) { this.children = [...items]; },
    addEventListener(name, handler) { this.listeners[name] = handler; },
    removeEventListener(name) { delete this.listeners[name]; },
    attributes: {},
    setAttribute(name, value) { this.attributes[name] = String(value); },
    getAttribute(name) { return this.attributes[name]; },
    removeAttribute(name) { delete this.attributes[name]; },
    insertBefore(item, before) {
      this.children = this.children.filter((child) => child !== item);
      const at = this.children.indexOf(before);
      this.children.splice(at < 0 ? this.children.length : at, 0, item);
      return item;
    },
    querySelector() { return null; },
    focus() { this.focused = true; },
  };
}

// All text an element would show, including its descendants.
function text(node) {
  return [node.textContent, ...node.children.map(text)].filter(Boolean).join(" | ");
}

// A document double: `nodes` maps element IDs to doubles.
function documentDouble(nodes = {}, extra = {}) {
  const listeners = {};
  const events = [];
  return {
    hidden: false, nodes, listeners, events,
    getElementById: (id) => nodes[id] || null,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => element(tag),
    addEventListener(name, handler) { (listeners[name] ||= []).push(handler); },
    dispatchEvent(event) {
      events.push(event);
      for (const handler of listeners[event.type] || []) handler(event);
      return true;
    },
    async ready() { for (const handler of listeners.DOMContentLoaded || []) await handler(); },
    ...extra,
  };
}

class CustomEventDouble {
  constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
}

const settle = () => new Promise((resolve) => setImmediate(resolve));

module.exports = { element, text, documentDouble, CustomEventDouble, settle };
