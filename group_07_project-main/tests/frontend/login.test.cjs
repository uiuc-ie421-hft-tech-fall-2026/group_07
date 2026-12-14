const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const test = require("node:test");

const page = fs.readFileSync(path.join(__dirname, "../../web/login.html"), "utf8");
const script = page.match(/<script>([\s\S]*?)<\/script>/)[1];

// Runs the sign-in page as an already signed-in visitor and returns where it sends them.
async function redirectFor(search) {
  const replaced = [];
  const location = {
    origin: "https://hub.example.com",
    search,
    replace: (target) => replaced.push(target),
  };
  const context = {
    URL,
    URLSearchParams,
    location,
    fetch: async () => ({ ok: true }),
    document: { getElementById: () => null },
  };
  await vm.runInNewContext(script, context);
  assert.equal(replaced.length, 1);
  return replaced[0];
}

test("sign-in only follows next to a path on this site", async () => {
  for (const next of ["/%09/evil.example", "/%0a/evil.example", "/%5C/evil.example",
                      "//evil.example", "https://evil.example/", "javascript:alert(1)"]) {
    assert.equal(await redirectFor(`?next=${next}`), "/", next);
  }
});

test("sign-in keeps a normal next path with its query and fragment", async () => {
  assert.equal(await redirectFor("?next=" + encodeURIComponent("/index.html?x=1#y")),
               "/index.html?x=1#y");
  assert.equal(await redirectFor(""), "/");
});
