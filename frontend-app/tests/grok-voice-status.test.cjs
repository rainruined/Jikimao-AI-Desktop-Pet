const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function load(file) {
  const source = fs.readFileSync(require.resolve("../src/" + file + ".ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  vm.runInNewContext(outputText, { exports, require: load });
  return exports;
}

test("all source and fallback labels are localized without losing the product or local recognition", () => {
  const { translate } = load("i18n");
  const app = fs.readFileSync(require.resolve("../src/App.tsx"), "utf8");
  const labels = Array.from(app.matchAll(/\["(ok|fallback|auth|timeout|unavailable)", "([^"]*Grok Voice 3\.0[^"]*)"\]/g));
  assert.equal(labels.length, 5);
  for (const [lang, local] of [["zh", /本机识别/], ["en", /local recognition/], ["ja", /端末での音声認識/], ["ko", /기기에서/]]) {
    const translated = new Set();
    for (const [, code, label] of labels) {
      const text = translate(lang, label);
      if (lang !== "zh") assert.notEqual(text, label);
      assert.match(text, /Grok Voice 3\.0/);
      assert.equal(local.test(text), code !== "ok");
      translated.add(text);
    }
    assert.equal(translated.size, 5);
  }
});
