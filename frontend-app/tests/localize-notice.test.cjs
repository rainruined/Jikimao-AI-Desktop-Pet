"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const ts = require("typescript");

// Load only the renderer's pure functions. Never start Electron or a server.
const modules = new Map();
function load(name, base = path.join(__dirname, "../src")) {
  const file = path.resolve(base, name + ".ts");
  if (modules.has(file)) return modules.get(file);
  const exports = {};
  const { outputText } = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  });
  vm.runInNewContext(outputText, {
    exports, window: {}, require: id => load(id, path.dirname(file)),
  }, { filename: file });
  modules.set(file, exports);
  return exports;
}
const { setLanguage } = load("i18n");
const { localizeNotice } = load("services/localizeNotice");
const { toolFeedback } = load("services/toolFeedback");
const locales = ["en", "ja", "ko"];

test("the active language selects every tool translation, preserving placeholders", () => {
  const catalog = load("locales/toolNotices").default;
  const slots = value => (value.match(/\{\d+\}/g) || []).sort();
  for (const locale of ["zh", ...locales]) {
    setLanguage(locale);
    for (const [key, row] of Object.entries(catalog)) {
      const result = localizeNotice(key);
      assert.equal(result, locale === "zh" ? key : row[locales.indexOf(locale)], key);
      assert.ok(result.length > 0);
      assert.deepEqual(slots(result), slots(key), key);
    }
  }
});

test("confirmation prompts preserve candidate site, authority, deadline and valid replies", () => {
  const site = "示例 {0} $&";
  const host = "example.test:8443";
  const text = "是否打开「" + site + "」的候选官网 " + host + "？请在 45 秒内回复「确认」或「取消」。";
  for (const [locale, yes, no] of [["en", "yes", "cancel"], ["ja", "はい", "キャンセル"], ["ko", "확인", "취소"]]) {
    setLanguage(locale);
    const value = localizeNotice(text);
    for (const parameter of [site, host, "45", yes, no]) assert.ok(value.includes(parameter), value);
  }
  setLanguage("zh");
  assert.equal(localizeNotice(text), text);
});

test("complete dynamic results retain all original values and never infer success", () => {
  const samples = [
    ["已请求启动应用「取消」。", "取消"],
    ["无法打开应用「App + 2」，请检查本机应用。", "App + 2"],
    ["正在等待确认是否打开网站 test.example。", "test.example"],
    ["等待你下一句话确认是否打开网站 test.example。", "test.example"],
    ["已打开网站 test.example。本次未能保存站点偏好。", "test.example"],
    ["已打开 test.example 的搜索结果。", "test.example"],
    ["已设好提醒，将在 09:17:08 提醒你。", "09:17:08"],
    ["已取消 23 条提醒。", "23"],
    ["生图请求失败（HTTP 502），请检查所选模型与接口。", "502"],
    ["鼠标已移动到 (93, 25)。", "93", "25"],
    ["已在 (77, 89) 点击 2 次。", "77", "89", "2"],
    ["已向上滚动 13 格。", "13"], ["已向下滚动 12 格。", "12"],
    ["主屏幕 1920×1080，鼠标像素坐标 (-60, 322)，不在主屏内。", "1920", "1080", "-60", "322"],
    ["主屏幕 1920×1080，鼠标像素坐标 (804, 208)，归一化 (419, 193)。", "1920", "1080", "804", "208", "419", "193"],
    ["已发送媒体键 volume_down，共 17 次。", "volume_down", "17"],
    ["已请求快进 12 秒。", "12"], ["已请求快退 16 秒。", "16"], ["已请求跳转到 30 秒。", "30"],
  ];
  for (const [input, ...parameters] of samples) {
    setLanguage("zh");
    assert.equal(localizeNotice(input), input);
    for (const locale of locales) {
      setLanguage(locale);
      const result = localizeNotice(input);
      assert.notEqual(result, input);
      for (const value of parameters) assert.ok(result.includes(value), result);
    }
  }
  setLanguage("en");
  assert.match(localizeNotice("已请求启动应用「取消」。"), /^Requested launch/);
  assert.match(localizeNotice("已打开网站 test.example。本次未能保存站点偏好。"), /Couldn’t save/);
});

test("unknown or truncated messages and user data are left intact", () => {
  for (const locale of locales) {
    setLanguage(locale);
    for (const input of [
      "未登记的操作…", "已打开其他内容。", "是否打开网站 test.example？请在",
      "已打开网站 test.example。\n另一段", "已设好提醒，将在 33:14:15 提醒你。",
      "note 已请求启动应用「Demo」。", "已请求启动应用「Demo」。note", "已请求启动应用「Demo",
      "constructor", "__proto__", "a {0} $& b",
    ]) assert.equal(localizeNotice(input), input);
  }
});

test("the tool notice uses only the UI message and known progress labels", () => {
  const event = { tool_name: "read_clipboard", tool_label: "读取剪贴板", content: "fixture-content" };
  setLanguage("en");
  assert.equal(localizeNotice(toolFeedback({ ...event, status: "running" }).text), "Reading the clipboard…");
  assert.equal(toolFeedback({ ...event, status: "completed" }), null);
  const result = toolFeedback({ ...event, status: "completed", ui_message: "已读取授权内容" });
  assert.equal(localizeNotice(result.text), "Read the information you allowed.");
  assert.equal(localizeNotice(toolFeedback({ tool_name: "open_app", status: "running" }).text), "Finding the app…");
});
