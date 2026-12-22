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

test("outfit errors tell users what to check in their selected language", () => {
  const { OutfitSwitchError } = load("services/api");
  const messages = [400, 404, 500, 502].map(status => new OutfitSwitchError(status).message);
  messages.push("角色已切换，请重新打开菜单选择立绘。");
  for (const text of messages) {
    const translations = ["zh", ...locales].map(locale => {
      setLanguage(locale);
      return localizeNotice(text);
    });
    assert.equal(translations[0], text);
    assert.equal(new Set(translations).size, 4);
    assert.ok(translations.every(value => value.trim()));
  }
});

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

test("new and legacy site questions keep the domain without countdowns or passwords", () => {
  const site = "示例 {0} $&";
  const host = "example.test:8443";
  const text = "是否打开「" + site + "」的候选官网 " + host + "？请在 45 秒内回复「确认」或「取消」。";
  for (const locale of ["en", "ja", "ko", "zh"]) {
    setLanguage(locale);
    const value = localizeNotice(text);
    for (const parameter of [site, host]) assert.ok(value.includes(parameter), value);
    assert.doesNotMatch(value, /45|yes|cancel|确认|取消|キャンセル|취소/i);
    assert.equal(localizeNotice("要打开「" + site + "」的官网 " + host + " 吗？"), value);
    assert.equal(localizeNotice("要打开 " + host + " 吗？"), localizeNotice("正在等待确认是否打开网站 " + host + "。"));
  }
  setLanguage("zh");
  assert.equal(localizeNotice(text), "要打开「" + site + "」的官网 " + host + " 吗？");
});

test("complete dynamic results retain all original values and never infer success", () => {
  const samples = [
    ["已请求启动应用「取消」。", "取消"],
    ["无法打开应用「App + 2」，请检查本机应用。", "App + 2"],
    ["要打开 test.example 吗？", "test.example"],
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

test("research uses public search notices even without a server label, distinct from opening a search page", () => {
  const request = { tool_name: "web_search", status: "running", content: "private-fixture", arguments: { query: "private-fixture" } };
  const old = "当前连接未启用联网搜索，请在设置中选择支持搜索的 Gemini 接口。";
  for (const locale of ["zh", ...locales]) {
    setLanguage(locale);
    const search = localizeNotice(toolFeedback(request).text);
    assert.equal(search, localizeNotice("联网查资料…"));
    assert.notEqual(search, localizeNotice(toolFeedback({ ...request, tool_name: "search_web" }).text));
    assert.equal(toolFeedback({ ...request, status: "completed" }), null);
    for (const message of [old, "请提供不含密码、密钥或私人路径的公开搜索关键词。", "请单独给出要检索的公开关键词。",
      "请提供简短的公开网址、关键词或作品名称。", "搜索没有返回可核对的来源，暂时无法确认。", "联网查询超时，请稍后再试。",
      "当前连接未启用联网搜索，请在设置中选择支持搜索的 Gemini 接口或 xAI Grok 4.7 直连。",
      "Grok 联网搜索未获授权，请检查当前角色的 xAI 密钥和搜索权限。",
      "Grok 联网搜索额度不足或请求过多，请检查 xAI 用量后再试。",
      "Grok 联网搜索暂时不可用，请稍后再试。"]) {
      const text = localizeNotice(toolFeedback({ ...request, status: "error", ui_message: message }).text);
      assert.equal(text === message, locale === "zh", message);
      for (const name of ["Gemini", "Grok", "4.7", "xAI"]) assert.equal(text.includes(name), message.includes(name), text);
      assert.doesNotMatch(text, /private-fixture/);
    }
  }
});

test("research permission explains both providers, keyword scope, extra cost and separate viewing permission", () => {
  const { renderToStaticMarkup } = require("react-dom/server");
  const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/components/ToolSettings.tsx"), "utf8"), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022, jsx: ts.JsxEmit.ReactJSX },
  });
  const tools = {};
  const modules = {
    react: { useEffect() {}, useState: initial => [initial ?? { research: false }, () => {}] },
    "react/jsx-runtime": require("react/jsx-runtime"), "lucide-react": { ChevronRight: () => null, Save: () => null },
    "../i18n": load("i18n"),
  };
  vm.runInNewContext(outputText, { exports: tools, require: id => modules[id] });
  for (const [locale, keywords, fee, separate] of [
    ["zh", /公开关键词/, /另行计费/, /后台陪看.*另行开启/],
    ["en", /public keywords/, /Extra charges/, /background.*separately/],
    ["ja", /公開情報のキーワード/, /検索料金/, /バックグラウンド.*別途/],
    ["ko", /공개 정보에 관한 검색어/, /별도 요금/, /백그라운드.*따로/],
  ]) {
    setLanguage(locale);
    const markup = renderToStaticMarkup(tools.ToolSettings({ base: "/local" }));
    const text = /id="tool-detail-research">(.+?)<\/div>/.exec(markup)[1];
    for (const phrase of [/Grok 4\.7/, /xAI/, /Gemini/, keywords, fee, separate]) assert.match(text, phrase);
    assert.doesNotMatch(markup, /checked=""/);
  }
});
