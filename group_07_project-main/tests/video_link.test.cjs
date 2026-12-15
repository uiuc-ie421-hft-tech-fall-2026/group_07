const test = require("node:test");
const assert = require("node:assert/strict");
const { copyVideoLink } = require("../web/video_link.js");

test("copies only a same-origin WHEP token link", async () => {
  let copied = null;
  const fetcher = async (path, options) => {
    assert.equal(path, "/api/video/token");
    assert.equal(options.credentials, "same-origin");
    return { ok: true, json: async () => ({ url: "/whep/hdmi/whep?token=abc", expires_in: 60 }) };
  };
  assert.equal(await copyVideoLink(fetcher, { writeText: async (url) => { copied = url; } },
    "https://hub.example"), 60);
  assert.equal(copied, "https://hub.example/whep/hdmi/whep?token=abc");
});

test("does not copy a foreign URL or a response without a token", async () => {
  const clipboard = { writeText: async () => assert.fail("should not copy") };
  for (const url of ("https://other.example/whep/hdmi/whep?token=abc", "/whep/hdmi/whep")) {
    await assert.rejects(copyVideoLink(async () => ({ ok: true, json: async () => ({ url }) }),
      clipboard, "https://hub.example"), /invalid player link/);
  }
});
