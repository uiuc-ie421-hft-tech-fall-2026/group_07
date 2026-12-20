const test = require("node:test");
const assert = require("node:assert/strict");
const { visibleSamples, spectrumColor } = require("../web/webcam_audio.js");

test("the audio chart retains only five minutes of valid spectrum samples", () => {
  const bands = Array(64).fill(-45);
  const data = { band_hz: 125, samples: [[99, -40, -20, bands], [101, -40, -20, bands],
    [399, -35, -18, bands], [400, -30, -12, [1]], [401, NaN, -4, bands], [404, -2, 0, bands]] };
  assert.deepEqual(visibleSamples(data, 400).map(sample => sample[0]), [101, 399]);
  assert.deepEqual(visibleSamples({ band_hz: 500, samples: data.samples }, 400), []);
});

test("spectrum color maps quiet and loud bins to distinct clamped colors", () => {
  assert.equal(spectrumColor(-101), spectrumColor(-90));
  assert.equal(spectrumColor(3), spectrumColor(0));
  assert.notEqual(spectrumColor(-90), spectrumColor(-45));
  assert.notEqual(spectrumColor(-45), spectrumColor(0));
});
