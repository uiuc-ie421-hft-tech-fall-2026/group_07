const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { statusLine, suggestedImage, mountHint, bootConfirmation, bootLine } = require("../web/vmedia.js");
const { element, documentDouble, settle } = require("./dom_double.cjs");

test("the status line says what the virtual CD holds", () => {
  assert.equal(statusLine({ devices: [] }), "This BMC reports no virtual CD drive.");
  assert.equal(statusLine({ devices: [{ media_types: ["Floppy"], inserted: false }, { media_types: ["CD"], inserted: false }] }),
    "The virtual CD is empty.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"], inserted: true }], share: { image: "smb://10.0.0.1/vmedia/a.iso" } }),
    "The virtual CD holds smb://10.0.0.1/vmedia/a.iso.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD", "DVD"], inserted: true, image: "https://h/b.iso" }] }),
    "The virtual CD holds https://h/b.iso.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"], inserted: false },
    { media_types: ["DVD"], inserted: true, image: "smb://a/v/c.iso" }] }),
    "The virtual CD holds smb://a/v/c.iso.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"], inserted: null, state: "unavailable",
    state_reason: "the member read redirected to a missing resource" }] }),
    "The virtual CD state is unavailable: the member read redirected to a missing resource.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"] }] }), "The virtual CD state is uncertain.");
});

test("the form starts at the first source and explains why it is hidden", () => {
  assert.equal(suggestedImage({ sources: ["smb://10.0.0.1/vmedia/", "https://h/"] }), "smb://10.0.0.1/vmedia/");
  assert.equal(suggestedImage({ sources: [] }), "");
  assert.match(mountHint({ server: "x9", sources: [] }, true), /Mounting is off for x9: list .*vmedia_sources/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, false), /Only operators and admins/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, true), /must lie under smb:\/\/a\/v\/\. .*does not reboot/);
});

test("the boot confirmation warns about an immediate reset and the result stays honest", () => {
  const confirmation = bootConfirmation("x9", "smb://a/v/rescue.iso", true, true);
  assert.match(confirmation, /Boot x9 .* NOW\?/);
  assert.match(confirmation, /persistent CD boot override \(UEFI requested\)/);
  assert.match(confirmation, /HARD RESET/);
  assert.match(confirmation, /interrupted/);
  assert.equal(bootLine({
    image: "smb://a/v/rescue.iso",
    mount: { image: "smb://a/v/rescue.iso", inserted: true },
    boot_device: { device: "cdrom", persistent: false, efi: false },
    power: { action: "reset", power_before: "on" },
  }), "The BMC accepted the boot sequence: smb://a/v/rescue.iso is inserted, a one-time CD boot override is set, " +
     "and power was on before the reset. Watch the server's screen to confirm that the image actually boots.");
  assert.match(bootLine({ mount: { inserted: false }, boot_device: {}, power: {} }),
    /did not confirm the image is inserted/);
});

test("operators insert, eject and boot an image from the Servers page", async () => {
  const ids = ["vmedia-card", "vmedia-server", "vmedia-read", "vmedia-status", "vmedia-form", "vmedia-image",
    "vmedia-mount", "vmedia-eject", "vmedia-boot", "vmedia-efi", "vmedia-persistent", "vmedia-hint", "vmedia-error"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["vmedia-card"].hidden = true;
  const document = documentDouble(nodes);
  const requests = [];
  const confirmations = [];
  let canMount = true;
  let allowBoot = true;
  let failBoot = false;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/vmedia.js"), "utf8"), {
    document,
    confirm: (text) => { confirmations.push(text); return allowBoot; },
    fetch: async (url, options) => {
      const method = (options && options.method) || "GET";
      requests.push([url, method, options && options.body]);
      let body;
      if (url === "/hub/api/vmedia") body = { can_mount: canMount, servers: [{ server: "a", sources: [] }, { server: "x9", sources: ["smb://10.0.0.1/vmedia/"] }] };
      else if (method === "GET") body = { devices: [{ media_types: ["CD"], inserted: false }] };
      else {
        const payload = JSON.parse(options.body);
        if (payload.action === "mount") body = { image: payload.image, inserted: true };
        else if (payload.action === "boot") {
          if (failBoot) return { ok: false, status: 503, json: async () => ({
            error: "boot stopped at power: power refused; the CD boot override was cleared; the image remains inserted",
            step: "power", completed: { mount: { image: payload.image, inserted: true } } }) };
          body = { image: payload.image, mount: { image: payload.image, inserted: true },
            boot_device: { device: "cdrom", persistent: payload.persistent, efi: payload.efi },
            power: { action: "reset", power_before: "on" }, power_before: "on" };
        } else body = { inserted: false };
      }
      return { ok: true, status: 200, json: async () => body };
    },
  });
  await document.ready();
  await settle();
  assert.equal(nodes["vmedia-card"].hidden, false);
  assert.deepEqual(nodes["vmedia-server"].children.map((option) => option.value), ["a", "x9"]);
  assert.equal(nodes["vmedia-server"].value, "x9");   // the first server with an image location
  assert.equal(nodes["vmedia-image"].value, "smb://10.0.0.1/vmedia/");
  assert.equal(nodes["vmedia-form"].hidden, false);
  assert.equal(nodes["vmedia-status"].textContent, "The virtual CD is empty.");
  assert.ok(requests.some(([url]) => url === "/hub/api/vmedia/x9"));

  nodes["vmedia-image"].value = "smb://10.0.0.1/vmedia/rescue.iso ";
  await nodes["vmedia-mount"].listeners.click();
  assert.deepEqual(requests.at(-1), ["/hub/api/vmedia/x9", "POST", JSON.stringify({ action: "mount", image: "smb://10.0.0.1/vmedia/rescue.iso" })]);
  assert.equal(nodes["vmedia-status"].textContent, "Inserted smb://10.0.0.1/vmedia/rescue.iso.");
  await nodes["vmedia-eject"].listeners.click();
  assert.deepEqual(requests.at(-1), ["/hub/api/vmedia/x9", "POST", JSON.stringify({ action: "unmount" })]);
  assert.equal(nodes["vmedia-status"].textContent, "Ejected.");

  nodes["vmedia-efi"].checked = true;
  await nodes["vmedia-boot"].listeners.click();
  assert.deepEqual(requests.at(-1), ["/hub/api/vmedia/x9", "POST", JSON.stringify({
    action: "boot", image: "smb://10.0.0.1/vmedia/rescue.iso", efi: true, persistent: false })]);
  assert.match(confirmations.at(-1), /HARD RESET/);
  assert.equal(nodes["vmedia-status"].textContent,
    "The BMC accepted the boot sequence: smb://10.0.0.1/vmedia/rescue.iso is inserted, a one-time CD boot override " +
    "with UEFI requested is set, and power was on before the reset. Watch the server's screen to confirm that the image actually boots.");
  const beforeCancel = requests.length;
  allowBoot = false;
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(requests.length, beforeCancel);

  allowBoot = true;
  failBoot = true;
  await nodes["vmedia-boot"].listeners.click();
  assert.match(nodes["vmedia-error"].textContent, /boot stopped at power/);
  assert.match(nodes["vmedia-error"].textContent, /CD boot override was cleared/);
  assert.match(nodes["vmedia-error"].textContent, /image remains inserted/);

  nodes["vmedia-server"].value = "a";
  nodes["vmedia-server"].listeners.change();
  await settle();
  assert.equal(nodes["vmedia-form"].hidden, true);   // no vmedia_sources: mounting is off
  assert.match(nodes["vmedia-hint"].textContent, /Mounting is off for a/);
});
