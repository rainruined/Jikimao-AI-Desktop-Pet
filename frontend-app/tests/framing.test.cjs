"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const test = require("node:test");
const ts = require("typescript");

const code = ts.transpileModule(fs.readFileSync(require.resolve("../src/services/framing.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText;
function fixture(storage) {
  const exports = {};
  const localStorage = storage && { getItem: k => storage.get(k), setItem: (k, v) => storage.set(k, v) };
  vm.runInNewContext(code, { exports, localStorage });
  return exports;
}
const normal = { name: "StarCat_Reactions", url: "/normal" };
const grok = { name: "GrokChan", url: "/grok", imported: true };

test("framing follows each outfit through live switches and restarts without changing its saved position", () => {
  const storage = new Map([["jikimao-pos:GrokChan", "legacy"]]);
  const lib = fixture(storage);
  const values = [];
  const off = lib.subscribeFraming(() => values.push(lib.getFraming(grok)));
  lib.setFraming(grok, "half");
  lib.setFraming(grok, "half");
  assert.deepEqual(values, ["half"]);
  assert.equal(lib.getFraming(normal), "full");
  assert.equal(fixture(storage).getFraming(grok), "half");
  off();
  lib.setFraming(grok, "full");
  assert.deepEqual(values, ["half"]);
  assert.equal(fixture(storage).getFraming(grok), "full");
  assert.equal(storage.get("jikimao-pos:GrokChan"), "legacy");
});

test("built-in chibi and lightweight appearances stay uncropped even with stale preferences", () => {
  const storage = new Map([["jikimao-frame:jikimao", "half"], ["jikimao-frame:GrokChan", "bad"]]);
  const lib = fixture(storage);
  for (const item of [{ name: "jikimao", url: "/chibi" }, { name: "jikimao_orbit", url: "builtin:orbit" }]) {
    assert.equal(lib.canFrame(item), false);
    assert.equal(lib.getFraming(item), "full");
    assert.equal(lib.visibleFraction(item, "half"), 1);
  }
  assert.equal(lib.getFraming(grok), "full");
  assert.ok(lib.canFrame({ name: "jikimao", url: "/custom", imported: true }));
  const session = fixture();
  session.setFraming(normal, "half");
  assert.equal(session.getFraming(normal), "half");
});

test("half-body crop magnifies around the visible center, keeping the original hit coordinates", () => {
  const lib = fixture();
  for (const model of [normal, grok]) {
    const fraction = lib.visibleFraction(model, "half");
    const half = lib.frameTransform(.21, fraction);
    const full = lib.frameTransform(.21, lib.visibleFraction(model, "full"));
    assert.equal(full.anchorY, .5);
    assert.ok(half.scale > full.scale);
    assert.ok(Math.abs(half.scale * half.anchorY - full.scale * full.anchorY) < 1e-8);
    assert.ok(Math.abs(half.scale * fraction - full.scale) < 1e-8);
    assert.ok(lib.insideFrame(.5, .21, fraction));
    assert.ok(lib.insideFrame(.4, .46, fraction));
    assert.ok(!lib.insideFrame(.5, fraction + .001, fraction));
    assert.ok(!lib.insideFrame(1.1, .26, fraction));
    assert.ok(!lib.insideFrame(.25, -.02, fraction));
    assert.ok(lib.insideFrame(.5, .88, 1));
    assert.ok(lib.canvasCrop(fraction, 406).includes("406px"));
    assert.equal(lib.canvasCrop(1, 406), "");
  }
  assert.ok(lib.insideFrame(.2, .563, lib.visibleFraction(grok, "half")));
});
