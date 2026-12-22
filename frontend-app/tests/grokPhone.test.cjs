"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const source = fs.readFileSync(require.resolve("../src/services/grokPhone.ts"), "utf8");
const lib = {};
vm.runInNewContext(ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
}).outputText, { exports: lib });

const rig = { name: "GrokChan", motionGroups: ["Phone", "Idle"] };
function turn(role = "grokchan", tap = false) {
  const cue = new lib.GrokPhoneCue();
  cue.connect(role);
  cue.begin(tap);
  return cue;
}

test("Grok's phone appears for a direct plea or a line about calling her own dad", () => {
  for (const text of [
    "I'm texting Dad.", "I’m calling my father!", "Let me message Daddy.", "Don't make me call my dad.",
    "I'll tell my dad on you!", "Texting Dad.", "Wait until my father hears about this!",
    "My dad will hear about this!", "Dad!", "Daddy, come get me!", "Daaaad!!", "Hey, Dad!",
    "That's it. Daddy? Help!", "【日】パパに電話する！\n【中】我现在就给爸爸打电话！",
    "[anger]【中】我去找我爸告状。", "爸爸，救我！", "我给我爸发个消息", "パパ、助けて！",
    "아빠한테 전화할 거야.", "아빠, 도와줘!",
  ]) assert.equal(turn().line(rig, text, 0), true, text);
});

test("ordinary phone talk, family references, other people and negations do not trigger a gesture", () => {
  for (const text of [
    "My dad has a new phone.", "I love my father.", "That's a dad joke.", "Daddy issues?",
    "He was texting Dad.", "Call your dad.", "I'll text your father.", "Your dad will hear about this!",
    "I'm not calling Dad.", "I won't text my dad.", "I'll call Dad's friend.", "Don't call me Daddy!",
    "My phone is missing.", "I sent a text.", "你爸说得对。", "我爸喜欢手机。", "我不给爸爸打电话。",
    "你该给你爸打个电话。", "パパに電話しないよ。", "아빠한테 전화 안 할 거야.",
  ]) assert.equal(turn().line(rig, text, 0), false, text);
});

test("both the chatting identity and the current rig must match, with no reactions to taps", () => {
  assert.equal(turn("jikimao_001").line(rig, "Dad!", 0), false);
  assert.equal(turn("grokchan", true).line(rig, "Dad!", 0), false);
  for (const other of [null, { ...rig, name: "jikimao" }, { ...rig, name: "StarCat_Reactions" },
                       { ...rig, motionGroups: ["Idle"] }]) {
    assert.equal(turn().line(other, "Dad!", 0), false);
  }
});

test("subtitle and voiced chunks share one cue, including pauses and duplicate subtitles", () => {
  const cue = turn();
  assert.equal(cue.line(rig, "Not fair!", 0), false);
  assert.equal(cue.line(rig, "I'm calling\n我马上给", 1), false);
  assert.equal(cue.line(rig, "my dad.\n爸爸打电话。", 1300), true);
  assert.equal(cue.line(rig, "Dad!", 2500), false);
  assert.equal(cue.line(rig, "I'm calling my dad.", 15000), false);
  cue.begin(false);
  assert.equal(cue.line(rig, "Dad!", 16000), true);
  cue.begin(false);
  assert.equal(cue.line(rig, "Dad!", 17000), false);
  assert.equal(cue.line(rig, "Dad!", 29000), false);
});

test("a new response, role change or interruption discards unfinished dialogue", () => {
  const cue = turn();
  assert.equal(cue.line(rig, "I'm calling", 0), false);
  cue.begin(false);
  assert.equal(cue.line(rig, "my dad.", 500), false);
  cue.end();
  assert.equal(cue.line(rig, "Dad!", 700), false);
  cue.begin(false);
  cue.connect("jikimao_001");
  assert.equal(cue.line(rig, "Daddy!", 10000), false);
});
