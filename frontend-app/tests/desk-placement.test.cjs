"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function load(name, context = {}) {
  const exports = {};
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText, { exports, Math, ...context });
  return exports;
}
const area = { x: 0, y: 0, width: 2048, height: 1104 };
const { figureBox, heightShare, scaleFor, within } = load("placement");
const figure = { src: "", canvas: { width: 1600, height: 2000 }, crop: { x: .25, y: .1, width: .5, height: .8 } };
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-9, `${a} != ${b}`);

test("a saved default brings her back to the same spot instead of adding it to the stock corner", () => {
  const { homePosition } = load("petViewport", { window: { petApi: { initialViewport: { area, left: 0, top: 0 } } } });
  const spot = { x: 369, y: -135 };
  const home = homePosition({ initialXshift: spot.x, initialYshift: spot.y });
  assert.deepEqual([home.x - area.width / 2, home.y - area.height / 2], [spot.x, spot.y]);
  const stock = homePosition({ initialXshift: 0, initialYshift: 0 });
  assert.ok(stock.x > area.width * .7 && stock.y > area.height * .6);
  assert.equal(homePosition({ initialXshift: 9000 }).x, area.width - 42);
});

test("the miniature shows her drawn outline where the desktop puts it, in either framing", () => {
  const place = { scale: .3, x: 200, y: 100 };
  const full = figureBox(figure, place, 1, area);
  near((full.left + full.width / 2) * area.width, area.width / 2 + place.x);
  near((full.top + full.height / 2) * area.height, area.height / 2 + place.y);
  near(full.height * area.height, 2000 * .3 * .8);
  assert.equal(full.shown, 1);
  const half = figureBox(figure, place, .56, area);
  // Half body is larger, still centred on the visible part, and cut at the waist.
  near(half.width / full.width, 1 / .56);
  near((half.left + half.width / 2) * area.width, area.width / 2 + place.x);
  near(half.shown, (.56 - .1) / .8);
  near((half.top + half.height * half.shown) * area.height, area.height / 2 + place.y + 2000 * .3 / 2);
});

test("size reads as a share of the screen and dragging stops where the desktop does", () => {
  near(heightShare(figure, scaleFor(figure, 56, area), area), 56);
  assert.deepEqual({ ...within({ scale: .4, x: 5000, y: -5000 }, area) }, { scale: .4, x: 982, y: -510 });
  assert.deepEqual({ ...within({ scale: .4, x: 12, y: 8 }, area) }, { scale: .4, x: 12, y: 8 });
});
