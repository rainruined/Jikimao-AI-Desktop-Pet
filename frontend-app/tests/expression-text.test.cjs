const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function load(name) {
  const source = fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, require: load });
  return exports;
}
const { expressionText: clean, displayHistory } = load("expressionText");

test("Grok controls disappear from both lines without modifying the spoken English", () => {
  const source = "【skeptical】\nIs that anger or a smirk?\n【smirk】\nI can see your smirk.";
  assert.equal(clean(source), "Is that anger or a smirk?\nI can see your smirk.");
  assert.equal(clean("【smirk】\r\nReally?\r\n［SMIRK］ 真的？"), "Really?\r\n真的？");
  assert.equal(clean("[joy]【英】Hi.\n【中】你好。"), "【英】Hi.\n【中】你好。");
  assert.equal(clean("[wink_l][smirk] Hello [joy] there [sleepy]!"), "Hello there!");
  assert.equal(clean("好【stunned】吧。"), "好吧。");
});

test("balanced, nested and full-width controls are removed without consuming the next reply", () => {
  for (const marker of ["[ smirk ]", "［ＳＭＩＲＫ］", "【【smirk】】", "【 [smirk] 】", "[[smirk]]",
    "[:smirk]", "【：smirk】", ": [smirk]", "：【skeptical】", "**[wink_r]**", "[expression: anger]"]) {
    assert.equal(clean(marker), "", marker);
    assert.equal(clean(marker + "\nOkay.\n好的。"), "Okay.\n好的。", marker);
  }
});

test("studio defaults, the Grok set and both live and socket model mappings work", () => {
  const generic = Object.keys(load("studio").emotionLabels);
  const grok = "neutral smile skeptical smirk wink_r wink_l giggle shy surprise stunned embarrassed sleepy awakened queen anger sadness blush joy";
  for (const name of [...generic, ...grok.split(" ")]) assert.equal(clean("[" + name + "] hi"), "hi");
  const socket = { emotionMap: { side_eye: 0 } };
  const outfit = { emotionMap: { 小恶魔: 13, "Bright Smile": 3, en: 8, 中: 9 } };
  assert.equal(clean("【SIDE_EYE】[小恶魔]［bright smile］Hi.", socket, outfit), "Hi.");
  assert.equal(clean("【中】[en][side_eye]", outfit), "【中】[en][side_eye]");
  assert.equal(clean("【side_eye】"), "【side_eye】");
});

test("normal prose, labels, Markdown, literal examples and links survive", () => {
  for (const text of [
    "anger", "smirk", "I saw his anger. Smirk at me!", "A smile (smirk) or （anger）?",
    "【消息】[README] 看看【第 3 集】与 [1]。", "[smirk at me] [smirking] [unknown]",
    "[smirk](https://example.org) ![joy](./pic.png) https://example.org/emoji/[smirk]?a=[star]",
    "[smirk]: https://example.org", "\\[smirk]", "`[anger]`",
    "```text\n[smirk]\n```", "【英】[EN]\n【韩】안녕\n【中】你好\n【日】こんにちは",
  ]) assert.equal(clean(text), text);
});

test("only assistant history is filtered, without mutating stored text or emitting empty rows", () => {
  const user = Object.freeze({ role: "human", content: "【smirk】是干什么用的？" });
  const answer = Object.freeze({ role: "ai", name: "Grok", timestamp: "1", content: "【side_eye】\nA smirk." });
  const rows = displayHistory([user, { role: "ai", content: "【skeptical】" }, answer], { emotionMap: { side_eye: 2 } });
  assert.equal(rows.length, 2);
  assert.equal(rows[0], user);
  assert.deepEqual({ ...rows[1] }, { ...answer, content: "A smirk." });
  assert.equal(answer.content, "【side_eye】\nA smirk.");
});
