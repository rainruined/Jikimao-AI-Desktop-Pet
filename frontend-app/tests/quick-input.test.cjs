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
    useEffect() {}, useRef: current => ({ current }), useMemo: create => create(),
    useSyncExternalStore: (_, read) => read(),
    createElement(tag, props) {
      if (tag === "input") elements.input = props;
      if (tag === "button" && props.title === "发送") elements.send = props;
    },
  };
  function load(name, exports) {
    const file = path.join(__dirname, "../src/components", name);
    const { outputText } = ts.transpileModule(fs.readFileSync(file, "utf8"), {
      fileName: file, compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS,
        jsx: ts.JsxEmit.React, esModuleInterop: true },
    });
    vm.runInNewContext(outputText, { exports, require: name => name === "react" ? react :
      name === "../i18n" ? { t: text => text } : name === "./useDraft" ? load("useDraft.ts", {}) : {} });
    return exports;
  }
  load("BottomInputBar.tsx", exports);
  exports.BottomInputBar({ open: true, isBusy: false, drafts: new Map([["cat", value]]), draftKey: "cat",
    onSendText: (...args) => calls.push(args) });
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

function draftWindows() {
  const exports = {};
  const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/components/useDraft.ts"), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const react = { useMemo: create => create() };
  vm.runInNewContext(outputText, { exports, require: () => react });
  return function mount(drafts, key) {
    const view = {};
    function render() {
      react.useSyncExternalStore = (subscribe, read) => {
        view.close ??= subscribe(render);
        return read();
      };
      view.input = exports.useDraft(true, drafts, key);
    }
    render();
    return view;
  };
}

test("the console stays in sync while hidden and cannot submit a stale draft", async () => {
  const mount = draftWindows(), drafts = new Map(), sent = [];
  const consoleWindow = mount(drafts, "cat");
  consoleWindow.input.edit("A");
  const old = consoleWindow.input;
  const bar = mount(drafts, "cat");
  assert.equal(bar.input.value, "A");
  bar.input.edit("B");
  assert.equal(consoleWindow.input.value, "B");
  await old.submit(text => sent.push(text));
  await consoleWindow.input.submit(text => sent.push(text));
  assert.deepEqual(sent, ["B"]);
  assert.equal(bar.input.value, "");
  assert.equal(drafts.has("cat"), false);
});

test("drafts survive role changes but stay private to a character and session", async () => {
  const mount = draftWindows(), drafts = new Map();
  const cat = mount(drafts, "cat");
  cat.input.edit("private");
  cat.close();
  const bat = mount(drafts, "bat");
  assert.equal(bat.input.value, "");
  bat.input.edit("other");
  assert.equal(mount(drafts, "cat").input.value, "private");
  assert.equal(mount(new Map(), "cat").input.value, "");
  assert.equal(bat.input.value, "other");
});

test("simultaneous sends share one lock and a late result cannot discard a newer edit", async () => {
  const mount = draftWindows(), drafts = new Map([["cat", "A"]]);
  const bar = mount(drafts, "cat"), panel = mount(drafts, "cat");
  let finish, calls = 0;
  const sending = bar.input.submit(() => { calls++; return new Promise(resolve => { finish = resolve; }); });
  await panel.input.submit(() => ++calls);
  assert.equal(calls, 1);
  panel.input.edit("B");
  panel.input.edit("A");
  finish(true);
  await sending;
  assert.equal(bar.input.value, "A");
  for (const fail of [() => false, () => Promise.reject(new Error("offline"))]) {
    await panel.input.submit(fail);
    assert.equal(bar.input.error, true);
    assert.equal(bar.input.value, "A");
    bar.input.edit("A");
    assert.equal(panel.input.error, false);
  }
  const stale = bar.input.submit(() => Promise.resolve(false));
  panel.input.edit("next");
  await stale;
  assert.equal(bar.input.error, false);
  assert.equal(bar.input.value, "next");
});
