const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, documentDouble, settle } = require("./dom_double.cjs");

test("the BMC tab sends confirmed virtual CD actions through kvm-web", async () => {
  const ids = ["bmc-vmedia-server", "bmc-vmedia-status", "bmc-vmedia-image", "bmc-vmedia-hint",
    "bmc-vmedia-insert", "bmc-vmedia-eject", "bmc-vmedia-refresh"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["bmc-vmedia-server"].add = function (option) {
    this.children.push(option);
    if (!this.value) this.value = option.value;
  };
  const document = documentDouble(nodes);
  const requests = [];
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/bmc_vmedia.js"), "utf8"), {
    document,
    Option: function (label, value) { return { label, value }; },
    confirm: () => true,
    fetch: async (url, options) => {
      requests.push([url, (options && options.method) || "GET", options && options.body]);
      const body = url === "/hub/api/vmedia" ?
        { can_mount: true, servers: [{ server: "x9", sources: ["smb://hub/vmedia/"] }] } :
        { devices: [{ media_types: ["CD"], inserted: false }] };
      return { ok: true, status: 200, json: async () => body };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["bmc-vmedia-server"].value, "x9");
  assert.equal(nodes["bmc-vmedia-image"].value, "smb://hub/vmedia/");
  assert.ok(requests.some(([url]) => url === "/api/bmc/virtual-media?server=x9"));

  nodes["bmc-vmedia-image"].value = "smb://hub/vmedia/rescue.iso";
  await nodes["bmc-vmedia-insert"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: "x9", action: "mount", image: "smb://hub/vmedia/rescue.iso" })));
  await nodes["bmc-vmedia-eject"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: "x9", action: "unmount" })));
});
