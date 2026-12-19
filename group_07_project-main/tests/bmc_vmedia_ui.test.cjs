const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, documentDouble, settle } = require("./dom_double.cjs");

test("the BMC tab sends confirmed virtual CD actions through kvm-web", async () => {
  const ids = ["bmc-vmedia-server", "bmc-vmedia-status", "bmc-vmedia-image", "bmc-vmedia-hint",
    "bmc-vmedia-insert", "bmc-vmedia-eject", "bmc-vmedia-boot", "bmc-vmedia-efi", "bmc-vmedia-persistent",
    "bmc-vmedia-refresh"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["bmc-vmedia-server"].add = function (option) {
    this.children.push(option);
    if (!this.value) this.value = option.value;
  };
  const document = documentDouble(nodes);
  const requests = [];
  const confirmations = [];
  let statusReads = 0;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/bmc_vmedia.js"), "utf8"), {
    document,
    Option: function (label, value) { return { label, value }; },
    confirm: (text) => { confirmations.push(text); return true; },
    fetch: async (url, options) => {
      const method = (options && options.method) || "GET";
      requests.push([url, method, options && options.body]);
      let body;
      if (url === "/hub/api/vmedia") body = { can_mount: true, servers: [{ server: "x9", sources: ["smb://hub/vmedia/"] }] };
      else if (method === "GET") {
        statusReads += 1;
        body = statusReads === 1 ? { devices: [{ media_types: ["CD"], inserted: null, state: "contradictory",
          state_reason: "Inserted is false while an image is still reported" }] } :
          { devices: [{ media_types: ["CD"], inserted: false }] };
      } else {
        const payload = JSON.parse(options.body);
        body = payload.action === "boot" ? { image: payload.image,
          mount: { image: payload.image, inserted: true },
          boot_device: { device: "cdrom", persistent: payload.persistent, efi: payload.efi },
          power: { action: "reset", power_before: "on" }, power_before: "on" } : { inserted: payload.action === "mount" };
      }
      return { ok: true, status: 200, json: async () => body };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["bmc-vmedia-server"].value, "x9");
  assert.equal(nodes["bmc-vmedia-image"].value, "smb://hub/vmedia/");
  assert.ok(requests.some(([url]) => url === "/api/bmc/virtual-media?server=x9"));
  assert.equal(nodes["bmc-vmedia-status"].textContent,
    "The virtual CD state is contradictory: Inserted is false while an image is still reported.");

  nodes["bmc-vmedia-image"].value = "smb://hub/vmedia/rescue.iso";
  await nodes["bmc-vmedia-insert"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: "x9", action: "mount", image: "smb://hub/vmedia/rescue.iso" })));
  await nodes["bmc-vmedia-eject"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: "x9", action: "unmount" })));

  nodes["bmc-vmedia-efi"].checked = true;
  nodes["bmc-vmedia-persistent"].checked = true;
  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: "x9", action: "boot", image: "smb://hub/vmedia/rescue.iso", efi: true, persistent: true })));
  assert.match(confirmations.at(-1), /HARD RESET/);
  assert.match(confirmations.at(-1), /persistent CD boot override \(UEFI requested\)/);
  assert.match(nodes["bmc-vmedia-status"].textContent, /rescue\.iso is inserted/);
  assert.match(nodes["bmc-vmedia-status"].textContent, /persistent CD boot override with UEFI requested/);
  assert.match(nodes["bmc-vmedia-status"].textContent, /power was on before the reset/);
});
