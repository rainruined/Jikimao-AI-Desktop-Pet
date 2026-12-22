"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const sky = {};
vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/starMap.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: sky, Math });
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

test("each character has a stable constellation that leaves room for her in the middle", () => {
  const ids = ["jikimao_001", "grokchan", "sample", "role_1", "role_2", "", "晴"];
  for (const id of ids) {
    const map = sky.starMap(id);
    assert.ok(same(map, sky.starMap(id)), id);
    assert.ok(map.stars.length >= 8 && map.lines.length >= 6, id);
    for (const { x, y, size } of map.stars) {
      assert.ok(x >= 0 && x <= 600 && y >= 0 && y <= 600 && [1, 2, 3].includes(size), id);
      assert.ok(x < 180 || x > 400, `${id} has a star behind her at ${x}`);
    }
    for (const [a, b] of map.lines) assert.ok(map.stars[a] && map.stars[b] && a !== b, id);
  }
  assert.equal(new Set(ids.map(id => JSON.stringify(sky.starMap(id)))).size, ids.length);
});

test("the sun is highest at noon, rises on the left and sets on the right", () => {
  const at = (h, m = 0) => new Date(2026, 11, 22, h, m);
  assert.deepEqual([12, 18, 0, 6].map(h => sky.dialAngle(at(h))), [0, 90, 180, 270]);
  assert.equal(sky.dialAngle(at(15)), 45);
  assert.deepEqual([5, 6, 17, 18].map(h => sky.isDaytime(at(h))), [false, true, true, false]);
});
