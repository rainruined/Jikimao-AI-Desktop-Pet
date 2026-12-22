"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/services/avatars.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
});
function faces(data = new Map(), broken = false, environment = {}) {
  const exports = {};
  vm.runInNewContext(outputText, { exports, Date, ...environment, window: { localStorage: {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => { if (broken) throw Error("full"); data.set(key, value); },
  } } });
  return exports;
}
const picture = text => "data:image/webp;base64," + Buffer.from(text).toString("base64");
const store = "jikimao.avatars.v1";
const pose = name => ({src: picture(name), canvas:{width:400,height:640}, crop:{x:0,y:0,width:1,height:1}});

test("a loading role cannot borrow its last outfit for the first frame", () => {
  const data = new Map();
  faces(data).keepFigure("cat", pose("chibi"), "jikimao");
  const ui = faces(data);
  assert.equal(ui.hasFigure("cat"), true);
  for (const missing of [undefined, "", "StarCat_Reactions"]) {
    assert.equal(ui.figureFor("cat", missing), undefined);
  }
  assert.equal(ui.figureFor("other", "jikimao"), undefined);
  assert.equal(ui.figureFor("cat", "jikimao").src, picture("chibi"));
  ui.keepFigure("cat", pose("regular"), "StarCat_Reactions");
  assert.equal(ui.figureFor("cat", "jikimao"), undefined);
  assert.equal(faces(data).figureFor("cat", "StarCat_Reactions").src, picture("regular"));
});

test("a late photo cannot repaint a different outfit or resurrect a removed role", async () => {
  const resolve = [];
  const ui = faces(new Map(), false, { Image: class {
    decode() { return new Promise(done => resolve.push(done)); }
  }});
  const old = ui.rememberFigure("cat", pose("chibi"), "jikimao");
  ui.keepFigure("cat", pose("regular"), "StarCat_Reactions");
  const removed = ui.rememberFigure("other", pose("old"), "old");
  ui.forgetPictures("other");
  for (const done of resolve) done();
  await Promise.all([old, removed]);
  assert.equal(ui.figureFor("cat", "StarCat_Reactions").src, picture("regular"));
  assert.equal(ui.hasFigure("other"), false);
});

test("a face shows head and shoulders for tall and chibi rigs, centred on the head", () => {
  const { bust, balance } = faces();
  // Outlines measured from the three public rigs.
  for (const [w, h, chin] of [[547, 993, .235], [507, 962, .235], [638, 945, .44]]) {
    const { x, y, size } = bust(w, h);
    assert.equal(y, 0);
    assert.ok(size <= w && x >= 0 && x + size <= w);
    // The whole head fits, and she does not shrink to a speck in the frame.
    assert.ok(size > h * chin * 1.12 && size < h * chin * 1.45, `${w}x${h}: ${size}`);
  }
  // A tail on the right widens the picture. The head is still left of its middle.
  const side = bust(638, 945, 285);
  assert.ok(Math.abs(side.x + side.size / 2 - 285) < 1e-9);
  assert.equal(bust(638, 945, 20).x, 0);
  assert.equal(bust(638, 945, 630).x, 638 - bust(638, 945).size);
  assert.equal(bust(300, 200).size, 128);
  const head = (x, y) => x >= 2 && x < 6 ? 255 : 0;
  assert.equal(balance(head, 10, 4), .4);
  assert.equal(balance(() => 0, 10, 4), .5);
});

test("faces are kept per character, survive a restart and tell everyone who shows them", () => {
  const data = new Map(), first = faces(data);
  let told = 0;
  const off = first.subscribeAvatars(() => ++told);
  first.keepAvatar("cat", picture("cat"));
  first.keepAvatar("cat", picture("cat"));
  first.keepAvatar("grok", picture("grok"));
  assert.equal(told, 2);
  assert.equal(first.avatarFor("cat"), picture("cat"));
  assert.equal(first.avatarFor("toString"), undefined);
  assert.equal(faces(data).avatarFor("grok"), picture("grok"));
  off();
  first.keepAvatar("cat", picture("new coat"));
  assert.equal(told, 2);
  const offline = faces(new Map(), true);
  offline.keepAvatar("cat", picture("cat"));
  assert.equal(offline.avatarFor("cat"), picture("cat"));
});

test("only small local pictures are accepted, and the oldest make room", () => {
  const data = new Map(), ui = faces(data);
  for (const src of ["https://example.invalid/a.png", "data:text/html;base64,AAAA", "data:image/svg+xml;base64,AAAA",
      "data:image/png;base64," + "A".repeat(90_000), "", undefined]) ui.keepAvatar("cat", src);
  ui.keepAvatar("", picture("nobody"));
  assert.equal(data.size, 0);
  const old = Object.fromEntries(Array.from({ length: 24 }, (_, i) => ["r" + i, { src: picture("r" + i), at: i + 1 }]));
  data.set(store, JSON.stringify({ ...old, bad: { src: "https://example.invalid/x", at: 99 }, worse: null }));
  const full = faces(data);
  assert.equal(full.avatarFor("bad"), undefined);
  full.keepAvatar("newest", picture("newest"));
  const kept = JSON.parse(data.get(store));
  assert.equal(Object.keys(kept).length, 24);
  assert.deepEqual([!!kept.r0, !!kept.r1, !!kept.newest], [false, true, true]);
  data.set(store, "{broken");
  assert.equal(faces(data).avatarFor("r1"), undefined);
});
