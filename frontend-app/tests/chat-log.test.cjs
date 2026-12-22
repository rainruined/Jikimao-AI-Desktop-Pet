"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/services/chatLog.ts"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
});
function load() {
  const exports = {}, clock = { now: new Date(2026, 11, 22, 15, 0, 0).getTime() };
  class FakeDate extends Date { static now() { return clock.now; } }
  vm.runInNewContext(outputText, { exports, Date: FakeDate, Math, Map, Set, Infinity });
  return { ...exports, clock, log: new exports.ChatLog() };
}
const plain = value => JSON.parse(JSON.stringify(value));
const brief = entries => plain(entries).map(e => [e.role, e.state, e.lines.join("|"), ...(e.images.length ? [e.images.length] : [])]);

test("a typed turn goes from waiting to spoken sentences to done", () => {
  const { log } = load();
  let told = 0;
  log.enter("cat");
  const off = log.subscribe(() => ++told);
  log.say("  现在几点了？ ");
  log.begin();
  assert.deepEqual(brief(log.entries("cat")), [["human", "done", "现在几点了？"], ["ai", "waiting", ""]]);
  log.note({ text: "联网查资料…", status: "running" });
  assert.equal(log.entries("cat").at(-1).notice.status, "running");
  log.line("三点了。\n三時だよ。");
  log.picture("http://127.0.0.1:1/generated-images/a.png");
  log.line("要不要喝茶？");
  assert.equal(log.entries("cat").at(-1).notice, undefined);
  log.finish();
  assert.deepEqual(brief(log.entries("cat"))[1], ["ai", "done", "三点了。\n三時だよ。|要不要喝茶？", 1]);
  const settled = log.entries("cat");
  log.finish(); log.stop(); log.fail(); log.note({ text: "late", status: "error" });
  assert.equal(log.entries("cat"), settled);
  assert.equal(told, 7);
  off();
});

test("interrupted, failed and silent turns leave an honest trace", () => {
  const { log } = load();
  log.enter("cat");
  log.begin(); log.finish();
  assert.deepEqual(brief(log.entries("cat")), []);
  log.begin(); log.stop();
  assert.deepEqual(brief(log.entries("cat")), []);
  log.begin(); log.line("一半"); log.stop();
  log.begin(); log.fail();
  log.begin(); log.note({ text: "没有找到。", status: "error" }); log.finish();
  assert.deepEqual(brief(log.entries("cat")), [["ai", "stopped", "一半"], ["ai", "failed", ""], ["ai", "done", ""]]);
  assert.equal(log.entries("cat").at(-1).notice.text, "没有找到。");
  // A reminder can speak without a new turn. A second turn closes the first.
  log.line("时间到了。");
  log.begin();
  assert.deepEqual(brief(log.entries("cat")).slice(-2), [["ai", "done", "时间到了。"], ["ai", "waiting", ""]]);
});

test("retry belongs only to the latest failed reply to a locally typed message", () => {
  const { log } = load();
  log.enter("cat");
  const retry = () => log.retryText("cat", log.entries("cat").at(-1));
  log.say("this question");
  log.begin();
  assert.equal(retry(), undefined);
  log.fail();
  const failed = log.entries("cat").at(-1);
  assert.equal(retry(), "this question");
  log.begin(); log.fail(); // spontaneous speech, no new question
  assert.equal(retry(), undefined);
  assert.equal(log.retryText("cat", failed), undefined);
  for (const close of ["finish", "stop"]) {
    log.say("already handled");
    log.begin(); log[close](); // an empty reply can disappear from the log
    log.begin(); log.fail();
    assert.equal(retry(), undefined);
  }
  log.say("not sent to another character");
  log.enter("bat");
  log.begin(); log.fail();
  assert.equal(log.retryText("bat", log.entries("bat").at(-1)), undefined);
  log.enter("cat");
  log.begin(); log.fail();
  assert.equal(retry(), undefined);
});

test("retry cannot turn a transcript into trusted text, regardless of event order", () => {
  for (const text of ["owner", "（别人的声音）bystander"]) {
    for (const late of [false, true]) {
      const { log } = load();
      log.enter("cat");
      log.say("unrelated typed question");
      if (!late) log.hear(text);
      log.begin();
      if (late) log.hear(text);
      log.fail();
      const failed = log.entries("cat").at(-1);
      assert.equal(failed.state, "failed");
      assert.equal(log.retryText("cat", failed), undefined);
    }
  }
});

test("a sentence continued after a pause is shown once, and strangers are marked", () => {
  const { log } = load();
  log.enter("cat");
  // The turn can start before the words arrive.
  log.begin();
  log.hear("今天");
  assert.deepEqual(brief(log.entries("cat")), [["human", "done", "今天"], ["ai", "waiting", ""]]);
  log.hear("今天 我们看什么");
  log.begin();
  assert.deepEqual(brief(log.entries("cat")), [["human", "done", "今天 我们看什么"], ["ai", "waiting", ""]]);
  log.line("看那部新番。"); log.finish();
  log.hear("今天 我们看什么 好呢");
  assert.equal(log.entries("cat").length, 3);
  log.hear("（别人的声音）快来吃饭");
  assert.deepEqual([log.entries("cat").at(-1).voice, log.entries("cat").at(-1).lines[0]], ["other", "快来吃饭"]);
});

test("each character keeps her own conversation while the window is open", () => {
  const { log, clock } = load();
  log.say("nobody is here yet");
  log.enter("cat");
  const met = log.since("cat");
  log.say("你好");
  clock.now += 60_000;
  log.enter("bat");
  log.say("Hi");
  log.enter("cat");
  log.say("我回来了");
  assert.deepEqual(brief(log.entries("cat")).map(e => e[2]), ["你好", "我回来了"]);
  assert.deepEqual(brief(log.entries("bat")).map(e => e[2]), ["Hi"]);
  assert.equal(log.since("cat"), met);
  assert.equal(log.since("stranger"), Infinity);
  for (let i = 0; i < 320; i++) log.say("第" + i);
  assert.equal(log.entries("cat").length, 300);
});

test("older history joins the session without repeating it", () => {
  const { log, earlier } = load();
  log.enter("cat");
  const rows = [
    { role: "human", content: "昨天", timestamp: "2026-12-21T20:00:00" },
    { role: "ai", content: "没有时间的旧消息" },
    { role: "human", content: "刚才", timestamp: "2026-12-22T14:59:59" },
    { role: "human", content: "本次", timestamp: "2026-12-22T15:00:00" },
    { role: "ai", content: "以后", timestamp: "2026-12-22T15:03:00" },
  ];
  assert.deepEqual(plain(earlier(rows, log.since("cat"))).map(m => m.content), ["昨天", "没有时间的旧消息", "刚才"]);
  assert.equal(earlier(rows, Infinity).length, 5);
});

test("a sentence and its translation are paired in the order of the speech bubble", () => {
  const { sentences, spoken } = load();
  const stored = "雨の日に聴いた曲？\n下雨那天听的那首吗？\n了解。\n明白了。";
  assert.deepEqual(plain(sentences(stored)), [
    { main: "雨の日に聴いた曲？", sub: "下雨那天听的那首吗？" }, { main: "了解。", sub: "明白了。" }]);
  assert.deepEqual(plain(sentences(stored, true))[0], { main: "下雨那天听的那首吗？", sub: "雨の日に聴いた曲？" });
  assert.deepEqual(plain(sentences("My phone?\n我的手机？\nNo way.\n", true)), [
    { main: "My phone?", sub: "我的手机？" }, { main: "No way." }]);
  assert.deepEqual(plain(sentences("My phone?\n我的手机？\n")), [{ main: "My phone?", sub: "我的手机？" }]);
  // Lists, one language, and rows that do not alternate stay as they are.
  for (const text of ["一行", "第一\n第二", "第一\n第二\n第三", "ねこ\nいぬ", "猫が好き\n喜欢猫\n喜欢狗\n犬も好き"])
    assert.ok(plain(sentences(text)).every(say => say.sub === undefined), text);
  assert.deepEqual(plain(spoken("三点了。\n三時だよ。")), { main: "三点了。", sub: "三時だよ。" });
  assert.deepEqual(plain(spoken("OK")), { main: "OK" });
});
