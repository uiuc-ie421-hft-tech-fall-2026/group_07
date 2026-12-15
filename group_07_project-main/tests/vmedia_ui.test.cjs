const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { statusLine, suggestedImage, mountHint } = require("../web/vmedia.js");
const { element, documentDouble, settle } = require("./dom_double.cjs");

test("the status line says what the virtual CD holds", () => {
  assert.equal(statusLine({ devices: [] }), "This BMC reports no virtual CD drive.");
  assert.equal(statusLine({ devices: [{ media_types: ["Floppy"], inserted: false }, { media_types: ["CD"], inserted: false }] }),
    "The virtual CD is empty.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"], inserted: true }], share: { image: "smb://10.0.0.1/vmedia/a.iso" } }),
    "The virtual CD holds smb://10.0.0.1/vmedia/a.iso.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD", "DVD"], inserted: true, image: "https://h/b.iso" }] }),
    "The virtual CD holds https://h/b.iso.");
});

test("the form starts at the first source and explains why it is hidden", () => {
  assert.equal(suggestedImage({ sources: ["smb://10.0.0.1/vmedia/", "https://h/"] }), "smb://10.0.0.1/vmedia/");
  assert.equal(suggestedImage({ sources: [] }), "");
  assert.match(mountHint({ server: "x9", sources: [] }, true), /Mounting is off for x9: list .*vmedia_sources/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, false), /Only operators and admins/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, true), /must lie under smb:\/\/a\/v\/\. .*does not reboot/);
});

test("operators insert and eject an image from the Servers page", async () => {
  const ids = ["vmedia-card", "vmedia-server", "vmedia-read", "vmedia-status", "vmedia-form", "vmedia-image",
    "vmedia-mount", "vmedia-eject", "vmedia-hint", "vmedia-error"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["vmedia-card"].hidden = true;
  const document = documentDouble(nodes);
  const requests = [];
  let canMount = true;
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web/vmedia.js"), "utf8"), {
    document,
    fetch: async (url, options) => {
      const method = (options && options.method) || "GET";
      requests.push([url, method, options && options.body]);
      let body;
      if (url === "/hub/api/vmedia") body = { can_mount: canMount, servers: [{ server: "a", sources: [] }, { server: "x9", sources: ["smb://10.0.0.1/vmedia/"] }] };
      else if (method === "GET") body = { devices: [{ media_types: ["CD"], inserted: false }] };
      else if (JSON.parse(options.body).action === "mount") body = { image: JSON.parse(options.body).image, inserted: true };
      else body = { inserted: false };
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

  nodes["vmedia-server"].value = "a";
  nodes["vmedia-server"].listeners.change();
  await settle();
  assert.equal(nodes["vmedia-form"].hidden, true);   // no vmedia_sources: mounting is off
  assert.match(nodes["vmedia-hint"].textContent, /Mounting is off for a/);
});
