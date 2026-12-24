const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const evidenceApi = require("../web/vmedia_boot_evidence.js");
const { statusLine, suggestedImage, mountHint, controlHint, bootConfirmation, bootLine } = require("../web/vmedia.js");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");
const fixtures = require("./vmedia_boot_fixtures.cjs");

const SOURCE = "smb://hub-vmedia.example/";

test("the status line says what the virtual CD holds", () => {
  assert.equal(statusLine({ devices: [] }), "This BMC reports no virtual CD drive.");
  assert.equal(statusLine({ devices: [{ media_types: ["Floppy"], inserted: false }, { media_types: ["CD"], inserted: false }] }),
    "The virtual CD is empty.");
  assert.equal(statusLine({ devices: [{ media_types: ["CD"], inserted: true }], share: { image: "smb://example/vmedia/a.iso" } }),
    "The virtual CD holds smb://example/vmedia/a.iso.");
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
  assert.equal(suggestedImage({ sources: ["smb://example/vmedia/", "https://h/"] }), "smb://example/vmedia/");
  assert.equal(suggestedImage({ sources: [] }), "");
  assert.match(mountHint({ server: "x9", sources: [] }, true), /Mounting is off for x9: list .*vmedia_sources/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, false), /Only operators and admins/);
  assert.match(mountHint({ server: "x9", sources: ["smb://a/v/"] }, true), /must lie under smb:\/\/a\/v\/\. .*does not reboot/);
  assert.match(controlHint({ server: "x9", sources: ["smb://a/v/"] }, true, true), /Read the drive completes successfully/);
});

test("flat rejections and lost 5xx envelopes are not the same evidence", () => {
  const denied = new Error("denied");
  denied.status = 403;
  denied.data = { error: "denied" };
  assert.equal(evidenceApi.bootFailureEvidence(denied).headline,
    "Boot request rejected before an orchestrated phase");

  const unavailable = new Error("bmc_unavailable");
  unavailable.status = 503;
  unavailable.data = { error: "bmc_unavailable" };
  const lost = evidenceApi.bootFailureEvidence(unavailable);
  assert.equal(lost.headline, "Boot response lost; command and restoration unknown");
  assert.match(lost.lines.join("\n"), /Command evidence: unknown/);
  assert.doesNotMatch(lost.lines.join("\n"), /no orchestrated boot phase/);
});

test("uncertain-power wording follows the structured no-second-dispatch fields", () => {
  const missing = { ...fixtures.powerDispatchUnknown };
  delete missing.second_reset_sent;
  const evidence = evidenceApi.bootPhaseEvidence(missing);
  assert.match(evidence.lines.join("\n"), /The response does not prove that only one power action was sent/);
  assert.doesNotMatch(evidence.lines.join("\n"), /No second reset or power command was sent/);
});

test("confirmation and accepted-command evidence separate acceptance from boot success", () => {
  const confirmation = bootConfirmation("x9", fixtures.IMAGE, true, false);
  assert.match(confirmation, /Boot x9 .* NOW\?/);
  assert.match(confirmation, /Server: x9/);
  assert.match(confirmation, new RegExp("Image: " + fixtures.IMAGE.replace(/[/.:]/g, "\\$&")));
  assert.match(confirmation, /one-time CD boot override \(next boot only\) with UEFI requested/);
  assert.match(confirmation, /HARD RESET/);
  assert.match(confirmation, /interrupted/);

  const evidence = evidenceApi.bootAcceptedEvidence(fixtures.acceptedOneTimeReset, { server: "x9", image: fixtures.IMAGE });
  assert.equal(evidence.headline, "Command accepted; boot result unknown");
  assert.equal(evidence.tone, "warn");
  const all = evidence.lines.join("\n");
  assert.match(all, /Command accepted: .*is inserted/);
  assert.match(all, /one-time CD boot override for the next boot only/);
  assert.match(all, /Boot result unknown/);
  assert.match(all, /Restoration: no rollback ran/);
  assert.match(all, /no automatic retry/);
  assert.doesNotMatch(all, /booted successfully|boot success/i);
  assert.match(bootLine(fixtures.acceptedOneTimeReset), /Boot result unknown/);
});

function bootPosts(requests) {
  return requests.filter(([, method, body]) => {
    if (method !== "POST" || !body) return false;
    try { return JSON.parse(body).action === "boot"; } catch { return false; }
  });
}

function installServersPage(options = {}) {
  const ids = ["vmedia-card", "vmedia-server", "vmedia-read", "vmedia-status", "vmedia-evidence", "vmedia-form",
    "vmedia-image", "vmedia-mount", "vmedia-eject", "vmedia-boot", "vmedia-efi", "vmedia-persistent",
    "vmedia-intent", "vmedia-hint", "vmedia-error"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["vmedia-card"].hidden = true;
  const document = documentDouble(nodes);
  const requests = [];
  const confirmations = [];
  const controls = {
    allowBoot: true,
    bootResponder: options.bootResponder || null,
  };
  const sandbox = {
    kvmServerFocus: options.focus,
    document,
    confirm: (text) => { confirmations.push(text); return controls.allowBoot; },
    fetch: async (url, fetchOptions) => {
      const method = (fetchOptions && fetchOptions.method) || "GET";
      requests.push([url, method, fetchOptions && fetchOptions.body]);
      if (url === "/hub/api/vmedia") {
        return { ok: true, status: 200, json: async () => ({ can_mount: options.canMount !== false,
          servers: [{ server: "a", sources: [] }, { server: "x9", sources: [SOURCE] }] }) };
      }
      if (method === "GET") {
        if (options.readDrive) return options.readDrive(url);
        return { ok: true, status: 200, json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
      }
      const payload = JSON.parse(fetchOptions.body);
      if (payload.action === "mount") {
        return { ok: true, status: 200, json: async () => ({ image: payload.image, inserted: true }) };
      }
      if (payload.action === "unmount") {
        return { ok: true, status: 200, json: async () => ({ inserted: false }) };
      }
      if (payload.action === "boot") {
        if (controls.bootResponder) return controls.bootResponder(payload, url);
        return { ok: true, status: 200, json: async () => ({
          ...fixtures.acceptedOneTimeReset,
          image: payload.image,
          mount: { ...fixtures.acceptedOneTimeReset.mount, image: payload.image },
          boot_device: { ...fixtures.acceptedOneTimeReset.boot_device,
            persistent: payload.persistent, efi: payload.efi },
        }) };
      }
      throw new Error("unexpected request " + url);
    },
  };
  for (const file of ["vmedia_boot_evidence.js", "vmedia.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web", file), "utf8"), sandbox, { filename: file });
  }
  return { nodes, document, requests, confirmations, controls };
}

async function readyServersPage(options) {
  const harness = installServersPage(options);
  await harness.document.ready();
  await settle();
  return harness;
}

function evidenceText(nodes) {
  return text(nodes["vmedia-evidence"]);
}

test("the Servers page shows the exact one-time intent, accepts once, and requires fresh state", async () => {
  const { nodes, requests, confirmations } = await readyServersPage();
  assert.equal(nodes["vmedia-card"].hidden, false);
  assert.deepEqual(nodes["vmedia-server"].children.map((option) => option.value), ["a", "x9"]);
  assert.equal(nodes["vmedia-server"].value, "x9");
  assert.equal(nodes["vmedia-image"].value, SOURCE);
  assert.equal(nodes["vmedia-form"].hidden, false);
  assert.equal(nodes["vmedia-status"].textContent, "The virtual CD is empty.");
  assert.match(nodes["vmedia-intent"].textContent, /server x9/);
  assert.match(nodes["vmedia-intent"].textContent, new RegExp(SOURCE.replace(/[/.:]/g, "\\$&")));
  assert.match(nodes["vmedia-intent"].textContent, /one-time CD boot override \(next boot only\)/);

  nodes["vmedia-image"].value = fixtures.IMAGE + " ";
  nodes["vmedia-image"].listeners.input();
  nodes["vmedia-efi"].listeners.change();
  nodes["vmedia-persistent"].listeners.change();
  assert.equal(bootPosts(requests).length, 0, "repeated intent renders must never submit a boot");

  await nodes["vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
  assert.equal(confirmations.length, 1);
  assert.match(confirmations[0], /Server: x9/);
  assert.match(confirmations[0], new RegExp("Image: " + fixtures.IMAGE.replace(/[/.:]/g, "\\$&")));
  assert.match(confirmations[0], /one-time CD boot override \(next boot only\)/);
  assert.deepEqual(JSON.parse(bootPosts(requests)[0][2]), {
    action: "boot", image: fixtures.IMAGE, efi: false, persistent: false });
  assert.equal(nodes["vmedia-status"].textContent, "Command accepted; boot result unknown");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Command accepted: .*rescue\.iso is inserted/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /Restoration: no rollback ran/);
  assert.match(evidence, /no automatic retry/);
  assert.doesNotMatch(evidence, /booted successfully|boot success/i);
  assert.equal(nodes["vmedia-boot"].disabled, true);
  assert.equal(nodes["vmedia-mount"].disabled, true);
  assert.equal(nodes["vmedia-eject"].disabled, true);
  assert.equal(nodes["vmedia-read"].disabled, false);
  assert.match(nodes["vmedia-hint"].textContent, /Read the drive completes successfully/);

  const postsBeforeRetry = bootPosts(requests).length;
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, postsBeforeRetry, "a stale boot state must not submit a retry");
  assert.equal(confirmations.length, 1, "a blocked retry does not even ask for confirmation");
  assert.match(nodes["vmedia-error"].textContent, /Read the drive successfully/);

  await nodes["vmedia-read"].listeners.click();
  assert.equal(nodes["vmedia-status"].textContent, "The virtual CD is empty.");
  assert.equal(nodes["vmedia-boot"].disabled, false, "a successful fresh read re-enables deliberate booting");
});

test("double-click and repeated renders cause exactly one Servers-page boot submission", async () => {
  const { nodes, requests, confirmations } = await readyServersPage();
  nodes["vmedia-image"].value = fixtures.IMAGE;
  nodes["vmedia-image"].listeners.input();
  const first = nodes["vmedia-boot"].listeners.click();
  const second = nodes["vmedia-boot"].listeners.click();
  await Promise.all([first, second]);
  await settle();
  assert.equal(confirmations.length, 1);
  assert.equal(bootPosts(requests).length, 1);
  nodes["vmedia-efi"].listeners.change();
  nodes["vmedia-persistent"].listeners.change();
  nodes["vmedia-image"].listeners.input();
  await settle();
  assert.equal(bootPosts(requests).length, 1, "rendering changed intent after the fact is not another submission");
});

test("partial rollback evidence names the phase, accepted step, restoration failure, and no retry", async () => {
  const { nodes, requests } = await readyServersPage({
    bootResponder: async () => ({ ok: false, status: 503, json: async () => fixtures.partialRollbackOverrideFailure }),
  });
  nodes["vmedia-image"].value = fixtures.IMAGE;
  nodes["vmedia-image"].listeners.input();
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
  assert.equal(nodes["vmedia-status"].textContent, "Boot stopped; restoration failed or is incomplete");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Phase: boot_device \(setting the CD boot override\)/);
  assert.match(evidence, /Command evidence: image insertion was confirmed/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /Restoration failed or incomplete/);
  assert.match(evidence, /clearing the CD boot override failed/);
  assert.match(evidence, /image inserted by this attempt was ejected/);
  assert.match(evidence, /no automatic retry/);
  assert.equal(nodes["vmedia-boot"].disabled, true);
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
});

test("a lost browser response is unknown, not a safe failure, and is never retried automatically", async () => {
  const { nodes, requests } = await readyServersPage({
    bootResponder: async () => { throw new Error("network disappeared"); },
  });
  nodes["vmedia-image"].value = fixtures.IMAGE;
  nodes["vmedia-image"].listeners.input();
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
  assert.equal(nodes["vmedia-status"].textContent, "Boot response lost; command and restoration unknown");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Command evidence: unknown/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /Restoration unknown/);
  assert.match(evidence, /no phase\/error fields were returned/);
  assert.match(evidence, /no automatic retry/);
  assert.equal(nodes["vmedia-boot"].disabled, true);
  await nodes["vmedia-read"].listeners.click();
  assert.equal(nodes["vmedia-boot"].disabled, false);
});

test("focus switches discard a late boot callback without rebinding the confirmed machine or image", async () => {
  let releaseBoot;
  const pending = new Promise((resolve) => { releaseBoot = resolve; });
  const { nodes, requests, confirmations } = await readyServersPage({
    bootResponder: () => pending.then(() => ({ ok: true, status: 200, json: async () => fixtures.acceptedOneTimeReset })),
  });
  nodes["vmedia-image"].value = fixtures.IMAGE;
  nodes["vmedia-image"].listeners.input();
  const click = nodes["vmedia-boot"].listeners.click();
  await settle();
  assert.equal(bootPosts(requests).length, 1);
  assert.match(confirmations[0], /Server: x9/);
  assert.match(confirmations[0], new RegExp("Image: " + fixtures.IMAGE.replace(/[/.:]/g, "\\$&")));

  nodes["vmedia-server"].value = "a";
  nodes["vmedia-server"].listeners.change();
  nodes["vmedia-server"].value = "x9";
  nodes["vmedia-server"].listeners.change();
  releaseBoot();
  await click;
  await settle();

  assert.equal(bootPosts(requests).length, 1);
  assert.deepEqual(JSON.parse(bootPosts(requests)[0][2]), {
    action: "boot", image: fixtures.IMAGE, efi: false, persistent: false });
  assert.equal(nodes["vmedia-evidence"].hidden, true, "the stale success callback is discarded");
  assert.doesNotMatch(nodes["vmedia-status"].textContent, /Command accepted/);
  assert.match(nodes["vmedia-status"].textContent, /outcome was discarded/);
  assert.equal(nodes["vmedia-boot"].disabled, true, "returning focus without a fresh read is not enough");

  await nodes["vmedia-read"].listeners.click();
  assert.equal(nodes["vmedia-boot"].disabled, false, "only the later successful read restores the action");
});

test("a cancelled boot confirmation sends no command and leaves actions usable", async () => {
  const { nodes, requests, confirmations, controls } = await readyServersPage();
  controls.allowBoot = false;
  nodes["vmedia-image"].value = fixtures.IMAGE;
  nodes["vmedia-image"].listeners.input();
  const postsBefore = requests.filter(([, method]) => method === "POST").length;
  await nodes["vmedia-boot"].listeners.click();
  assert.equal(confirmations.length, 1);
  assert.equal(requests.filter(([, method]) => method === "POST").length, postsBefore);
  assert.equal(nodes["vmedia-boot"].disabled, false);
  assert.equal(nodes["vmedia-evidence"].hidden, true);
});

test("without the hub's mount permission the Servers-page controls stay hidden", async () => {
  const { nodes } = await readyServersPage({ canMount: false });
  assert.equal(nodes["vmedia-form"].hidden, true);
  assert.match(nodes["vmedia-hint"].textContent, /Only operators and admins/);
});

test("operators still insert and eject an image from the Servers page", async () => {
  const { nodes, requests } = await readyServersPage();
  assert.ok(requests.some(([url]) => url === "/hub/api/vmedia/x9"));
  nodes["vmedia-image"].value = fixtures.IMAGE + " ";
  nodes["vmedia-image"].listeners.input();
  await nodes["vmedia-mount"].listeners.click();
  assert.deepEqual(requests.at(-1), ["/hub/api/vmedia/x9", "POST", JSON.stringify({ action: "mount", image: fixtures.IMAGE })]);
  assert.equal(nodes["vmedia-status"].textContent, "Inserted " + fixtures.IMAGE + ".");
  await nodes["vmedia-eject"].listeners.click();
  assert.deepEqual(requests.at(-1), ["/hub/api/vmedia/x9", "POST", JSON.stringify({ action: "unmount" })]);
  assert.equal(nodes["vmedia-status"].textContent, "Ejected.");

  nodes["vmedia-server"].value = "a";
  nodes["vmedia-server"].listeners.change();
  await settle();
  assert.equal(nodes["vmedia-form"].hidden, true);
  assert.match(nodes["vmedia-hint"].textContent, /Mounting is off for a/);
});

test("media follows server focus even while the previous drive is still responding", async () => {
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const { nodes, document, requests } = await readyServersPage({ focus: "a", readDrive: async url => {
    const first = url.endsWith("/a");
    if (first) await pending;
    return { ok: true, json: async () => ({ devices: [{ inserted: true, image: first ? "a.iso" : "x9.iso" }] }) };
  } });
  assert.equal(nodes["vmedia-server"].value, "a");
  nodes["vmedia-persistent"].checked = true;
  document.dispatchEvent({ type: "servers:focus", detail: { server: "x9" } });
  release();
  await settle();
  assert.equal(nodes["vmedia-server"].value, "x9");
  assert.equal(nodes["vmedia-image"].value, SOURCE);
  assert.equal(nodes["vmedia-persistent"].checked, false);
  assert.match(nodes["vmedia-status"].textContent, /x9\.iso/);
  document.dispatchEvent({ type: "servers:focus", detail: { server: "missing" } });
  assert.equal(nodes["vmedia-card"].hidden, true);
  assert.equal(nodes["vmedia-boot"].disabled, true);
  assert.ok(requests.every(([, method]) => method === "GET"));
});

function heldMedia(reply) {
  let release;
  const held = new Promise((resolve) => { release = resolve; });
  const nodes = Object.fromEntries(["vmedia-card", "vmedia-server", "vmedia-read", "vmedia-status", "vmedia-evidence",
    "vmedia-form", "vmedia-image", "vmedia-mount", "vmedia-eject", "vmedia-boot", "vmedia-efi", "vmedia-persistent",
    "vmedia-intent", "vmedia-hint", "vmedia-error"].map((id) => [id, element()]));
  const document = documentDouble(nodes);
  const sandbox = { document, fetch: async (url, options) => {
    if (url === "/hub/api/vmedia") return { ok: true, status: 200, json: async () =>
      ({ can_mount: true, servers: [{ server: "x9", sources: [SOURCE] }, { server: "x10", sources: [SOURCE] }] }) };
    if (options.method !== "POST") return { ok: true, status: 200, json: async () => ({ devices: [] }) };
    await held;
    return reply;
  } };
  for (const file of ["vmedia_boot_evidence.js", "vmedia.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web", file), "utf8"), sandbox, { filename: file });
  }
  return { nodes, document, release };
}
const refused = { ok: false, status: 502, json: async () => ({ error: "the BMC refused the image" }) };
const done = { ok: true, status: 200, json: async () => ({ image: "a.iso" }) };

test("insert and eject results are shown even if the form was edited while they ran", async () => {
  for (const [button, reply, error, status] of [
    ["vmedia-mount", refused, "the BMC refused the image", ""], ["vmedia-mount", done, "", "Inserted a.iso."],
    ["vmedia-eject", refused, "the BMC refused the image", ""], ["vmedia-eject", done, "", "Ejected."],
  ]) {
    const { nodes, document, release } = heldMedia(reply);
    await document.ready();
    await settle();
    const running = nodes[button].listeners.click();
    nodes["vmedia-efi"].checked = true;
    nodes["vmedia-efi"].listeners.change();
    nodes["vmedia-image"].listeners.input();
    release();
    await running;
    assert.equal(nodes["vmedia-error"].textContent, error);
    assert.equal(nodes["vmedia-status"].textContent, status);
    assert.equal(nodes[button].disabled, false);
  }
});

test("an insert result is not shown on a server switched to while it ran", async () => {
  for (const reply of [refused, done]) {
    const { nodes, document, release } = heldMedia(reply);
    await document.ready();
    await settle();
    const running = nodes["vmedia-mount"].listeners.click();
    nodes["vmedia-server"].value = "x10";
    nodes["vmedia-server"].listeners.change();
    release();
    await running;
    assert.equal(nodes["vmedia-error"].textContent, "");
    assert.doesNotMatch(nodes["vmedia-status"].textContent, /Inserted|refused/);
  }
});
