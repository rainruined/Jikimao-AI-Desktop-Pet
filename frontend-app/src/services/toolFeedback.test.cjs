"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const src = fs.readFileSync(require.resolve("./toolFeedback.ts"), "utf8");
const { outputText } = ts.transpileModule(src, {
  compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
});
const lib = {};
vm.runInNewContext(outputText, { exports: lib });

const base = "http://127.0.0.1:12493";
const name = "20261212_131415_a84ee0f13b96813388906833_48dd3907ee11fa35358f4aee9ee58a09.png";
const path = "/generated-images/" + name;
const tag = '<img class="jikimao-img" src="' + base + path + '" alt="' + name + '">';

test("the image queue and gallery agree on server-owned picture URLs", () => {
  assert.equal(lib.pictureMessage(base, tag), base + path);
  assert.equal(lib.generatedImageUrl(base + "/", path, name), base + path);
  const legacy = "20261212_131415.jpg";
  assert.equal(lib.generatedImageUrl(base, "/generated-images/" + legacy, legacy),
    base + "/generated-images/" + legacy);
});
test("a model cannot embed an arbitrary resource or a second HTML tag", () => {
  for (const text of [tag.replace(base, "http://127.0.0.1:8317"),
    tag.replace(base, "https://external.example"), tag.replace(base, "//external.example"),
    tag.replace(base, "data:foo,"), tag.replace(base, "file://"),
    tag.replace(path, path + "?key=other"), tag.replace(path, "/files/" + name),
    tag.replaceAll(name, "../" + name), tag.replaceAll(name, "%2e%2e%2f" + name),
    tag.replaceAll(name, "any.svg"), tag.replace(name, "other.png"), tag + tag,
    tag.replace("alt", "onerror"), tag.replace(' class="jikimao-img"', "")]) {
    assert.equal(lib.pictureMessage(base, text), null, text);
  }
  assert.equal(lib.generatedImageUrl("http://external.example:12493", path, name), null);
  assert.equal(lib.generatedImageUrl(base, path, null), null);
});
test("report only a trusted UI result, never raw arguments or a presumed success", () => {
  const event = { tool_name: "open_url", status: "completed", content: "SECRET" };
  assert.equal(lib.toolFeedback(event), null);
  assert.equal(lib.toolFeedback({ ...event, tool_name: "remember", ui_message: "SECRET" }), null);
  assert.equal(lib.toolFeedback({ ...event, status: "running" }).text, "正在检查网址…");
  assert.equal(lib.toolFeedback({ ...event, ui_message: "等待确认" }).text, "等待确认");
  const failed = lib.toolFeedback({ ...event, status: "error" });
  assert.equal(failed.status, "error");
  assert.doesNotMatch(failed.text, /SECRET|成功/);
  assert.equal(lib.toolFeedback({ ...event, ui_message: "a".repeat(1000) }).text.length, 160);
});

test("an interrupted silent picture cannot advance the next turn", () => {
  const source = fs.readFileSync(require.resolve("./audioPlayer.ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  });
  const exports = {}, timers = [], seen = [];
  vm.runInNewContext(outputText, { exports, window: { setTimeout: (fn) => timers.push(fn) } });
  const player = new exports.AudioQueuePlayer({
    onPlayStart: (p) => seen.push(p.id), onVolume() {}, onQueueEmpty: () => seen.push("end"),
  });
  player.enqueue({ id: "old picture", audio: null });
  player.stopAll();
  player.enqueue({ id: "new", audio: null });
  player.enqueue({ id: "last", audio: null });
  timers.shift()();
  assert.deepEqual(seen, ["old picture", "new"]);
  timers.shift()();
  timers.shift()();
  assert.deepEqual(seen, ["old picture", "new", "last", "end"]);
});

test("capability labels never display a clipboard payload", () => {
  const event = {tool_name:"read_clipboard",tool_label:"读取剪贴板",content:"PRIVATE"};
  assert.equal(lib.toolFeedback({...event,status:"running"}).text,"读取剪贴板…");
  assert.equal(lib.toolFeedback({...event,status:"completed"}),null);
  assert.equal(lib.toolFeedback({...event,status:"completed",ui_message:"已读取"}).text,"已读取");
});
