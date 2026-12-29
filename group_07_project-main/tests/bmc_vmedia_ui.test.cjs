const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { element, text, documentDouble, settle } = require("./dom_double.cjs");
const fixtures = require("./vmedia_boot_fixtures.cjs");

const SOURCE = "smb://hub-vmedia.example/";
const SERVER = fixtures.SERVER;
const OTHER = "x10-lab";

function bootPosts(requests) {
  return requests.filter(([, method, body]) => {
    if (method !== "POST" || !body) return false;
    try { return JSON.parse(body).action === "boot"; } catch { return false; }
  });
}

function acceptedFor(payload) {
  return {
    ...fixtures.acceptedOneTimeReset,
    server: payload.server,
    image: payload.image,
    mount: { ...fixtures.acceptedOneTimeReset.mount, image: payload.image },
    boot_device: { ...fixtures.acceptedOneTimeReset.boot_device,
      server: payload.server, persistent: payload.persistent, efi: payload.efi },
    power: { ...fixtures.acceptedOneTimeReset.power, server: payload.server },
  };
}

function installBmcTab(options = {}) {
  const ids = ["bmc-vmedia-server", "bmc-vmedia-status", "bmc-vmedia-evidence", "bmc-vmedia-image",
    "bmc-vmedia-intent", "bmc-vmedia-hint", "bmc-vmedia-insert", "bmc-vmedia-eject", "bmc-vmedia-boot",
    "bmc-vmedia-efi", "bmc-vmedia-persistent", "bmc-vmedia-refresh"];
  const nodes = Object.fromEntries(ids.map((id) => [id, element()]));
  nodes["bmc-vmedia-server"].add = function (option) {
    this.children.push(option);
    if (!this.value) this.value = option.value;
  };
  const document = documentDouble(nodes);
  const requests = [];
  const confirmations = [];
  const controls = {
    allowBoot: true,
    bootResponder: options.bootResponder || null,
    statusResponder: options.statusResponder || null,
  };
  const windowListeners = {};
  const sandbox = {
    document,
    location: { hash: options.hash || "" },
    addEventListener: (name, handler) => { windowListeners[name] = handler; },
    confirm: (text) => { confirmations.push(text); return controls.allowBoot; },
    fetch: async (url, fetchOptions) => {
      const method = (fetchOptions && fetchOptions.method) || "GET";
      requests.push([url, method, fetchOptions && fetchOptions.body]);
      if (url === "/hub/api/vmedia") {
        return { ok: true, status: 200, json: async () => ({ can_mount: true,
          servers: [{ server: SERVER, sources: [SOURCE] }, { server: OTHER, sources: [SOURCE] }] }) };
      }
      if (method === "GET") {
        if (controls.statusResponder) return controls.statusResponder(url);
        return { ok: true, status: 200, json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
      }
      const payload = JSON.parse(fetchOptions.body);
      if (payload.action === "mount") return { ok: true, status: 200, json: async () => ({ inserted: true, image: payload.image }) };
      if (payload.action === "unmount") return { ok: true, status: 200, json: async () => ({ inserted: false }) };
      if (payload.action === "boot") {
        if (controls.bootResponder) return controls.bootResponder(payload, url);
        return { ok: true, status: 200, json: async () => acceptedFor(payload) };
      }
      throw new Error("unexpected request " + url);
    },
  };
  for (const file of ["vmedia_boot_evidence.js", "bmc_vmedia.js"]) {
    vm.runInNewContext(fs.readFileSync(path.join(__dirname, "../web", file), "utf8"), sandbox, { filename: file });
  }
  return { nodes, document, requests, confirmations, controls, sandbox, windowListeners };
}

test("the BMC tab reports contradictory and uncertain virtual CD states without calling them empty", async () => {
  let reads = 0;
  const { nodes } = await readyBmcTab({
    statusResponder: () => {
      reads += 1;
      const body = reads === 1
        ? { devices: [{ media_types: ["CD"], inserted: null, state: "contradictory",
            state_reason: "Inserted is false while an image is still reported" }] }
        : { devices: [{ media_types: ["CD"] }] };
      return { ok: true, status: 200, json: async () => body };
    },
  });
  assert.equal(nodes["bmc-vmedia-status"].textContent,
    "The virtual CD state is contradictory: Inserted is false while an image is still reported.");
  await nodes["bmc-vmedia-refresh"].listeners.click();
  await settle();
  assert.equal(nodes["bmc-vmedia-status"].textContent, "The virtual CD state is uncertain.");
});

async function readyBmcTab(options) {
  const harness = installBmcTab(options);
  await harness.document.ready();
  await settle();
  return harness;
}

function evidenceText(nodes) {
  return text(nodes["bmc-vmedia-evidence"]);
}

test("the BMC tab sends confirmed media actions and explains an accepted boot without claiming boot success", async () => {
  const { nodes, requests, confirmations } = await readyBmcTab();
  assert.equal(nodes["bmc-vmedia-server"].value, SERVER);
  assert.equal(nodes["bmc-vmedia-image"].value, SOURCE);
  assert.ok(requests.some(([url]) => url === "/api/bmc/virtual-media?server=" + SERVER));
  assert.match(nodes["bmc-vmedia-intent"].textContent, new RegExp("server " + SERVER));
  assert.match(nodes["bmc-vmedia-intent"].textContent, /one-time CD boot override \(next boot only\)/);

  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  await nodes["bmc-vmedia-insert"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: SERVER, action: "mount", image: fixtures.IMAGE })));
  await nodes["bmc-vmedia-eject"].listeners.click();
  assert.ok(requests.some(([url, method, body]) => url === "/api/bmc/virtual-media" && method === "POST" &&
    body === JSON.stringify({ server: SERVER, action: "unmount" })));

  nodes["bmc-vmedia-efi"].checked = true;
  nodes["bmc-vmedia-efi"].listeners.change();
  nodes["bmc-vmedia-persistent"].checked = true;
  nodes["bmc-vmedia-persistent"].listeners.change();
  assert.match(nodes["bmc-vmedia-intent"].textContent, /persistent CD boot override \(every boot until changed\) with UEFI requested/);
  await nodes["bmc-vmedia-boot"].listeners.click();
  const posts = bootPosts(requests);
  assert.equal(posts.length, 1);
  assert.deepEqual(JSON.parse(posts[0][2]), {
    server: SERVER, action: "boot", image: fixtures.IMAGE, efi: true, persistent: true });
  assert.match(confirmations.at(-1), new RegExp("Server: " + SERVER));
  assert.match(confirmations.at(-1), new RegExp("Image: " + fixtures.IMAGE.replace(/[/.:]/g, "\\$&")));
  assert.match(confirmations.at(-1), /persistent CD boot override \(every boot until changed\) with UEFI requested/);
  assert.match(confirmations.at(-1), /HARD RESET/);
  assert.equal(nodes["bmc-vmedia-status"].textContent, "Command accepted; boot result unknown");
  assert.equal(nodes["bmc-vmedia-status"].dataset.tone, "warn");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Command accepted: .*rescue\.iso is inserted/);
  assert.match(evidence, /persistent CD boot override/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /Restoration: no rollback ran/);
  assert.match(evidence, /no automatic retry/);
  assert.doesNotMatch(evidence, /booted successfully|boot success/i);
  assert.equal(nodes["bmc-vmedia-boot"].disabled, true);
  assert.equal(nodes["bmc-vmedia-eject"].disabled, true);
  assert.equal(nodes["bmc-vmedia-refresh"].disabled, false);

  await nodes["bmc-vmedia-refresh"].listeners.click();
  assert.equal(nodes["bmc-vmedia-status"].textContent, "The virtual CD is empty.");
  assert.equal(nodes["bmc-vmedia-boot"].disabled, false, "a successful fresh read permits a deliberate later attempt");
});

test("unknown boot after a power-dispatch reply loss keeps acceptance, boot and restoration separate", async () => {
  const { nodes, requests, confirmations } = await readyBmcTab({
    bootResponder: async () => ({ ok: false, status: 503, json: async () => fixtures.powerDispatchUnknown }),
  });
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
  assert.equal(confirmations.length, 1);
  assert.equal(nodes["bmc-vmedia-status"].textContent, "Boot result unknown after a lost power response");
  assert.equal(nodes["bmc-vmedia-status"].dataset.tone, "warn");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Phase: power_dispatch \(dispatching the power action\)/);
  assert.match(evidence, /image insertion was confirmed/);
  assert.match(evidence, /one-time CD boot override for the next boot only was confirmed/);
  assert.match(evidence, /one power action was dispatched, but whether it reached the BMC is uncertain/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /No second reset or power command was sent/);
  assert.match(evidence, /Restoration deliberately limited/);
  assert.match(evidence, /CD boot override was cleared/);
  assert.match(evidence, /deliberately left inserted because the power command may have been delivered/);
  assert.match(evidence, /Reconciliation: Treat the power command as possibly delivered/);
  assert.match(evidence, /Check the audit record for exactly one power dispatch/);
  assert.match(evidence, /no automatic retry/);
  assert.doesNotMatch(evidence, /booted successfully|boot success/i);
  assert.equal(nodes["bmc-vmedia-boot"].disabled, true);
  assert.equal(nodes["bmc-vmedia-eject"].disabled, true, "even manual eject waits for fresh state after uncertain power");

  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1, "the uncertain boot is not retried");
  assert.equal(confirmations.length, 1);
  await nodes["bmc-vmedia-refresh"].listeners.click();
  assert.equal(nodes["bmc-vmedia-boot"].disabled, false);
});

test("restoration failure evidence keeps the partial rollback and final media uncertainty visible", async () => {
  const { nodes, requests } = await readyBmcTab({
    bootResponder: async () => ({ ok: false, status: 503, json: async () => fixtures.restorationFailureMediaLeft }),
  });
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.equal(bootPosts(requests).length, 1);
  assert.equal(nodes["bmc-vmedia-status"].textContent, "Boot stopped; restoration failed or is incomplete");
  assert.equal(nodes["bmc-vmedia-status"].dataset.tone, "fault");
  const evidence = evidenceText(nodes);
  assert.match(evidence, /Phase: power_state \(checking power state\)/);
  assert.match(evidence, /Command evidence: image insertion was confirmed/);
  assert.match(evidence, /CD boot override for the next boot only was confirmed/);
  assert.match(evidence, /Boot result unknown/);
  assert.match(evidence, /Restoration failed or incomplete/);
  assert.match(evidence, /CD boot override was cleared/);
  assert.match(evidence, /ejecting the image during rollback failed: unmount reply lost/);
  assert.match(evidence, /final media insertion state is unknown/);
  assert.match(evidence, /no automatic retry/);
  assert.equal(nodes["bmc-vmedia-boot"].disabled, true);
});

test("a cancelled BMC-tab confirmation sends nothing and does not create stale boot state", async () => {
  const { nodes, requests, confirmations, controls } = await readyBmcTab();
  controls.allowBoot = false;
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  const postsBefore = requests.filter(([, method]) => method === "POST").length;
  await nodes["bmc-vmedia-insert"].listeners.click();
  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.equal(confirmations.length, 2);
  assert.equal(requests.filter(([, method]) => method === "POST").length, postsBefore);
  assert.equal(nodes["bmc-vmedia-boot"].disabled, false);
  assert.equal(nodes["bmc-vmedia-evidence"].hidden, true);
});

test("double-clicking the BMC tab boot button submits once", async () => {
  const { nodes, requests, confirmations } = await readyBmcTab();
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  const first = nodes["bmc-vmedia-boot"].listeners.click();
  const second = nodes["bmc-vmedia-boot"].listeners.click();
  await Promise.all([first, second]);
  await settle();
  assert.equal(confirmations.length, 1);
  assert.equal(bootPosts(requests).length, 1);
});

test("a stale BMC-tab callback is discarded after server focus changes", async () => {
  let releaseBoot;
  const pending = new Promise((resolve) => { releaseBoot = resolve; });
  const { nodes, requests } = await readyBmcTab({
    bootResponder: () => pending.then(() => ({ ok: true, status: 200,
      json: async () => fixtures.acceptedOneTimeReset })),
  });
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  const click = nodes["bmc-vmedia-boot"].listeners.click();
  await settle();
  assert.equal(bootPosts(requests).length, 1);
  assert.deepEqual(JSON.parse(bootPosts(requests)[0][2]), {
    server: SERVER, action: "boot", image: fixtures.IMAGE, efi: false, persistent: false });

  nodes["bmc-vmedia-server"].value = OTHER;
  nodes["bmc-vmedia-server"].listeners.change();
  nodes["bmc-vmedia-server"].value = SERVER;
  nodes["bmc-vmedia-server"].listeners.change();
  releaseBoot();
  await click;
  await settle();

  assert.equal(bootPosts(requests).length, 1);
  assert.equal(nodes["bmc-vmedia-evidence"].hidden, true, "the late success evidence is not rendered");
  assert.doesNotMatch(nodes["bmc-vmedia-status"].textContent, /Command accepted/);
  assert.match(nodes["bmc-vmedia-status"].textContent, /outcome was discarded/);
  assert.equal(nodes["bmc-vmedia-boot"].disabled, true);
  await nodes["bmc-vmedia-refresh"].listeners.click();
  assert.equal(nodes["bmc-vmedia-boot"].disabled, false);
});

test("the BMC tab starts on the server whose console is open and follows the console", async () => {
  const { nodes, requests, sandbox, windowListeners } = await readyBmcTab({ hash: "#console=" + OTHER });
  assert.equal(nodes["bmc-vmedia-server"].value, OTHER);
  assert.ok(requests.some(([url]) => url === "/api/bmc/virtual-media?server=" + OTHER));
  assert.match(nodes["bmc-vmedia-intent"].textContent, new RegExp("server " + OTHER));

  sandbox.location.hash = "#console=" + SERVER;
  windowListeners.hashchange();
  await settle();
  assert.equal(nodes["bmc-vmedia-server"].value, SERVER);
  assert.ok(requests.some(([url]) => url === "/api/bmc/virtual-media?server=" + SERVER));

  // A console for a server without BMC virtual media, or the plain IP-KVM console, leaves the choice alone.
  for (const hash of ["#console=not-a-bmc", "#console"]) {
    sandbox.location.hash = hash;
    windowListeners.hashchange();
    assert.equal(nodes["bmc-vmedia-server"].value, SERVER);
  }
});

test("switching servers resets UEFI and persistent boot flags and clears prior status tone", async () => {
  let failFirst = true;
  const { nodes } = await readyBmcTab({
    statusResponder: () => {
      if (failFirst) {
        failFirst = false;
        return { ok: false, status: 503, json: async () => ({ error: "BMC timeout" }) };
      }
      return { ok: true, status: 200, json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
    },
  });
  assert.equal(nodes["bmc-vmedia-status"].dataset.tone, "fault");
  nodes["bmc-vmedia-efi"].checked = true;
  nodes["bmc-vmedia-efi"].listeners.change();
  nodes["bmc-vmedia-persistent"].checked = true;
  nodes["bmc-vmedia-persistent"].listeners.change();

  nodes["bmc-vmedia-server"].value = OTHER;
  nodes["bmc-vmedia-server"].listeners.change();
  await settle();

  assert.equal(nodes["bmc-vmedia-efi"].checked, false);
  assert.equal(nodes["bmc-vmedia-persistent"].checked, false);
  assert.equal(nodes["bmc-vmedia-status"].dataset.tone, undefined);
  assert.match(nodes["bmc-vmedia-intent"].textContent, /one-time CD boot override \(next boot only\)/);
  assert.doesNotMatch(nodes["bmc-vmedia-intent"].textContent, /UEFI|persistent/);
});

test("editing the image URL during a refresh still updates drive status and clears stale boot interlock", async () => {
  let releaseRefresh = null;
  let reads = 0;
  const { nodes } = await readyBmcTab({
    statusResponder: () => {
      reads += 1;
      if (reads === 1) {
        return { ok: true, status: 200, json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
      }
      return new Promise((resolve) => {
        releaseRefresh = () => resolve({ ok: true, status: 200,
          json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) });
      });
    },
  });
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  await nodes["bmc-vmedia-boot"].listeners.click();
  assert.equal(nodes["bmc-vmedia-boot"].disabled, true);

  const refreshing = nodes["bmc-vmedia-refresh"].listeners.click();
  await settle();
  nodes["bmc-vmedia-image"].value = SOURCE + "next.iso";
  nodes["bmc-vmedia-image"].listeners.input();
  releaseRefresh();
  await refreshing;
  await settle();

  assert.equal(nodes["bmc-vmedia-status"].textContent, "The virtual CD is empty.");
  assert.equal(nodes["bmc-vmedia-boot"].disabled, false);
});

test("switching servers during an in-flight refresh automatically reads the newly selected server", async () => {
  let releaseFirst = null;
  let reads = 0;
  const { nodes, requests } = await readyBmcTab({
    statusResponder: (url) => {
      reads += 1;
      if (reads === 1) {
        return { ok: true, status: 200,
          json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
      }
      if (url.endsWith("server=" + SERVER) && !releaseFirst) {
        return new Promise((resolve) => {
          releaseFirst = () => resolve({ ok: true, status: 200,
            json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: true, image: "old.iso" }] }) });
        });
      }
      return { ok: true, status: 200,
        json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: true, image: "other.iso" }] }) };
    },
  });
  const refreshing = nodes["bmc-vmedia-refresh"].listeners.click();
  await settle();
  nodes["bmc-vmedia-server"].value = OTHER;
  nodes["bmc-vmedia-server"].listeners.change();
  releaseFirst();
  await refreshing;
  await settle();

  assert.equal(nodes["bmc-vmedia-status"].textContent, "Inserted: other.iso");
  assert.ok(requests.some(([url, method]) => method === "GET" && url === "/api/bmc/virtual-media?server=" + OTHER));
});

test("editing intent while a mount is in flight reports the discarded outcome instead of sticking on Inserting", async () => {
  let releaseMount = null;
  let reads = 0;
  const { nodes } = await readyBmcTab({
    statusResponder: () => {
      reads += 1;
      if (reads === 1) {
        return { ok: true, status: 200, json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: false }] }) };
      }
      return new Promise((resolve) => {
        releaseMount = () => resolve({ ok: true, status: 200,
          json: async () => ({ devices: [{ id: "CD1", media_types: ["CD"], inserted: true, image: fixtures.IMAGE }] }) });
      });
    },
  });
  nodes["bmc-vmedia-image"].value = fixtures.IMAGE;
  nodes["bmc-vmedia-image"].listeners.input();
  const mounting = nodes["bmc-vmedia-insert"].listeners.click();
  await settle();
  nodes["bmc-vmedia-image"].value = SOURCE + "edited.iso";
  nodes["bmc-vmedia-image"].listeners.input();
  releaseMount();
  await mounting;
  await settle();

  assert.match(nodes["bmc-vmedia-status"].textContent, /outcome was discarded/);
});
