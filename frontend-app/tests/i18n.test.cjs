"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

const directory = path.resolve(__dirname, "../src");
const modules = new Map();
function load(id, context = {}) {
  if (!modules.has(id)) {
    const source = fs.readFileSync(path.join(directory, id + ".ts"), "utf8");
    modules.set(id, ts.transpileModule(source, { compilerOptions: {
      target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
    } }).outputText);
  }
  const exports = {};
  vm.runInNewContext(modules.get(id), { exports, ...context, require: name => load(name) });
  return exports;
}

test("the bundled Grok-chan rig has a localized label for each of its reactions", () => {
  const rig = path.resolve(directory, "../../body/jikimao-server/live2d-models/GrokChan/GrokChan.model3.json");
  const { Expressions, Motions } = JSON.parse(fs.readFileSync(rig, "utf8").replace(/^\uFEFF/, "")).FileReferences;
  const { translate } = load("i18n");
  assert.equal(Expressions.length, 18);
  assert.equal(Object.keys(Motions).length, 7);
  for (const lang of ["en", "ja", "ko"]) {
    for (const { Name } of Expressions) {
      const translated = translate(lang, Name);
      assert.notEqual(translated, Name);
      assert.equal(translated.slice(0, 3), Name.slice(0, 3));
      if (lang !== "ja") assert.doesNotMatch(translated, /\p{Script=Han}/u);
    }
  }
});

test("locale dictionaries agree on shared terms and preserve all numbered parameters", () => {
  const variables = s => Array.from(s.matchAll(/\{(\d+)\}/g), m => m[1]).sort().join(",");
  const keys = new Map();
  const runtime = load("i18n");
  for (const file of fs.readdirSync(path.join(directory, "locales")).filter(n => n.endsWith(".ts"))) {
    const catalog = load("./locales/" + file.slice(0, -3)).default;
    for (const [source, labels] of Object.entries(catalog)) {
      assert.equal(labels.length, 3, source);
      if (keys.has(source)) assert.equal(JSON.stringify(labels), keys.get(source), source);
      keys.set(source, JSON.stringify(labels));
      ["en", "ja", "ko"].forEach((lang, i) => {
        assert.ok(labels[i].trim(), file + " / " + source);
        assert.equal(variables(source), variables(labels[i]), file + " / " + source);
        assert.equal(runtime.translate(lang, source), labels[i], file + " / " + source);
      });
    }
  }
  assert.ok(keys.has("本人声纹") && keys.has("跳过录制") && keys.has("她用什么语言回复"));
});

test("install and tray preferences take precedence, callbacks cannot echo forever", () => {
  const preference = "jikimao.uiLanguage.v1";
  const localStorage = new Map([[preference, "ko"]]);
  const messages = [];
  const ui = load("i18n", { window: {
    petApi: { uiLanguage: "ja", setUiLanguage: l => messages.push(l) },
    localStorage: { getItem: k => localStorage.get(k), setItem: (k, v) => localStorage.set(k, v) },
  } });
  assert.equal(ui.language(), "ja");
  const renders = [];
  const off = ui.subscribeLanguage(() => renders.push(ui.language()));
  ui.setLanguage("en");
  ui.setLanguage("en", true);
  ui.setLanguage("ko", true);
  ui.setLanguage("__proto__");
  off();
  ui.setLanguage("zh");
  assert.equal(localStorage.get(preference), "zh");
  assert.deepEqual(messages, ["en", "zh"]);
  assert.deepEqual(renders, ["en", "ko"]);
});

test("system locales and missing terms fall back safely, user parameters stay literal", () => {
  const { detectLanguage, translate } = load("i18n");
  for (const [raw, key] of [["zh-Hans", "zh"], ["JA_jp", "ja"], ["ko-KR", "ko"], ["fr", "en"]])
    assert.equal(detectLanguage(raw), key);
  for (const id of ["constructor", "unknown", "toString", "__proto__"])
    assert.equal(translate("ko", id), id);
  assert.ok(translate("en", "已换上 {0}", "{0} $& 日记").includes("{0} $& 日记"));
});
