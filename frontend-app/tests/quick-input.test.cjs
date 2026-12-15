"use strict";
const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const ts = require("typescript");

function inputBar(value) {
  const elements = {}, calls = [], exports = {};
  const react = {
    useEffect() {}, useRef: current => ({ current }), useState: () => [value, () => {}],
    createElement(tag, props) {
      if (tag === "input") elements.input = props;
      if (tag === "button" && props.title === "发送") elements.send = props;
    },
  };
  const file = path.join(__dirname, "../src/components/BottomInputBar.tsx");
  const { outputText } = ts.transpileModule(fs.readFileSync(file, "utf8"), {
    fileName: file, compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS,
      jsx: ts.JsxEmit.React, esModuleInterop: true },
  });
  vm.runInNewContext(outputText, { exports, require: name =>
    name === "react" ? react : name === "../i18n" ? { t: text => text } : {} });
  exports.BottomInputBar({ open: true, isBusy: false, onSendText: (...args) => calls.push(args) });
  const enter = nativeEvent => elements.input.onKeyDown({
    key: "Enter", nativeEvent: nativeEvent || {}, preventDefault() {},
  });
  return { ...elements, calls, enter };
}

test("IME selection cannot send a message or release keyboard focus", () => {
  const { input, enter, calls } = inputBar("  看屏幕  ");
  input.onCompositionStart();
  enter();
  input.onCompositionEnd();
  enter({ isComposing: true });
  enter({ keyCode: 229 });
  assert.deepEqual(calls, []);
  enter({ keyCode: 13 });
  assert.deepEqual(calls, [["看屏幕", true]]);
});

test("empty and mouse submits are distinct from a confirmed Enter key", () => {
  const empty = inputBar(" \t ");
  empty.enter();
  empty.send.onClick();
  assert.deepEqual(empty.calls, []);
  const bar = inputBar("fixture");
  bar.send.onClick();
  assert.deepEqual(bar.calls, [["fixture", false]]);
});
