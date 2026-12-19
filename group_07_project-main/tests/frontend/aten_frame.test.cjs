// Exercise the actual browser ES modules on Node 18+, without a BMC.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const { pathToFileURL } = require("node:url");

test("AST2100 reports complete coverage, partial updates and sleep separately", async (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "aten-frame-"));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const core = path.join(__dirname, "../../web/vendor/aten-novnc/core");
  fs.writeFileSync(path.join(dir, "package.json"), '{"type":"module"}');
  for (const part of ["decoders/aten", "util/logging.js"]) {
    fs.cpSync(path.join(core, part), path.join(dir, part), { recursive: true });
  }
  global.window = {};
  t.after(() => { delete global.window; });
  const { default: Decoder } = await import(pathToFileURL(path.join(dir, "decoders/aten/atenast2100.js")));
  const decoder = new Decoder();
  const tiles = [];
  const display = { width: 16, height: 8, blitImage(x, y) { tiles.push([x, y]); } };
  function frame(bits, width = 16, height = 8) {
    // 4:4:4. A 5 flag and three zero bits draw one solid 8x8 tile. 9 ends the update.
    const data = Buffer.alloc(20);
    data.writeUInt16BE(444, 2);
    for (let i = 0; i < bits.length; i += 32) {
      data.writeUInt32LE(parseInt(bits.slice(i, i + 32).padEnd(32, "0"), 2), 4 + i / 8);
    }
    const sock = { rQwait: () => false, rQshift32: () => data.length, rQshiftBytes: () => data };
    assert.equal(decoder.decodeRect(0, 0, width, height, sock, display, 24), true);
  }
  const tile = "0101000", end = "1001";
  frame(tile + tile + end);
  assert.deepEqual(tiles, [[0, 0], [8, 0]]);
  assert.equal(decoder.fullFrame, true);
  frame(tile + end);
  assert.equal(decoder.fullFrame, false);
  frame(tile + "1101" + "0000000000000000" + "000" + end); // repeat tile zero
  assert.equal(decoder.fullFrame, false);
  frame(tile + tile + "0010"); // invalid control flag after painting
  assert.equal(decoder.fullFrame, false);
  frame(end, 64896, 65056);
  assert.equal(decoder.screenOff, true);
  assert.equal(decoder.painted, false);
  // RFB already resized the display before calling the decoder.
  display.width = 8;
  display.height = 16;
  frame(tile + tile + end, 8, 16);
  assert.equal(decoder.screenOff, false);
  assert.equal(decoder.fullFrame, true);
  assert.deepEqual(tiles.slice(-2), [[0, 0], [0, 8]]);
});
