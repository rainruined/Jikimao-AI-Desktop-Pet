"use strict";
// Execute the real component with in-memory hooks, requests and playback.
// No DOM, audio device, shell or network is needed for first-launch behavior.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

const source = fs.readFileSync(require.resolve("../src/components/VoiceSettings.tsx"), "utf8");
const { outputText } = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
});
const draft = { provider: "voicevox", voice: "58", language: "ja", speed: 1, port: 8880, model: "" };
const endpoint = "/api/jkm/voice";

function panel(initial) {
  const calls = [], slots = [], effects = [], module = {};
  let count, dirty = true, tree, base = "one";
  const ui = { calls, initial, fail: false, played: 0 };
  const hooks = {
    useState(value) {
      const i = count++;
      if (!(i in slots)) slots[i] = value;
      return [slots[i], next => {
        const n = typeof next === "function" ? next(slots[i]) : next;
        if (!Object.is(n, slots[i])) dirty = true;
        slots[i] = n;
      }];
    },
    useRef(value) {
      return slots[count++] ??= { current: value };
    },
    useEffect(run, deps) {
      const i = count++, old = slots[i];
      if (old && deps.every((x, j) => Object.is(x, old.deps[j]))) return;
      effects.push(() => {
        old?.clean?.();
        slots[i] = { deps, clean: run() };
      });
    },
  };
  const jsx = (type, props) => ({ type, props });
  const substitutes = {
    react: hooks, "react/jsx-runtime": { jsx, jsxs: jsx }, "lucide-react": {},
    "../i18n": { language: () => "zh", t: (key, ...args) => key.replace(/\{(\d+)\}/g, (_, i) => args[i]) },
    "../services/config": { resolveBackendUrl: (base, path) => base + path },
    "../services/api": { fetchVoiceSpeakers: () => { throw Error("legacy probe"); } },
    "./VoiceSettings.css": {},
  };
  function response(data, ok = true) {
    return { ok, status: ok ? 200 : 503, json: async () => data, blob: async () => ({}) };
  }
  vm.runInNewContext(outputText, {
    exports: module, AbortController, require: key => substitutes[key],
    Audio: class { pause() {} async play() { ui.played++; } },
    URL: { createObjectURL: () => "mock", revokeObjectURL() {} },
    fetch: async (url, options) => {
      calls.push([options.method || "GET", url]);
      if (options.method === "POST") {
        if (ui.fail) return response({ detail: "测试验证失败" }, false);
        if (url.endsWith("/preview")) return response({});
        ui.initial = { ...ui.initial, enabled: true, current: JSON.parse(options.body) };
        return response(ui.initial.current);
      }
      if (url.endsWith(endpoint)) return response({ default: draft, current: draft, ...ui.initial });
      if (url.endsWith("provider=windows")) return response([{ id: "local-zh", label: "晴天", language: "zh" }]);
      if (url.endsWith("provider=voicevox")) return response([{ id: "58", label: "猫使ビィ · ノーマル", language: "ja" }]);
      throw Error("Unexpected endpoint");
    },
  });
  const all = node => (Array.isArray(node) ? node.flatMap(all) :
    node && typeof node === "object" ? [node, ...all(node.props.children)] : [node]);
  ui.text = () => all(tree).filter(v => typeof v === "string").join("");
  ui.settle = async () => {
    for (let i = 0; i < 20; i++) {
      if (dirty) {
        dirty = false;
        count = 0;
        tree = module.VoiceSettings({ base, volume: 0.8 });
        effects.splice(0).forEach(run => run());
      }
      await new Promise(resolve => setImmediate(resolve));
      if (!dirty) return;
    }
    assert.fail("Voice panel did not settle");
  };
  ui.click = async (key, value) => {
    const button = all(tree).find(v => v?.type === "button" && v.props[key] === value);
    assert.ok(button && !button.props.disabled, value);
    button.props.onClick();
    await ui.settle();
  };
  ui.switchBase = async value => { base = value; dirty = true; await ui.settle(); };
  return ui;
}

test("opening a cold portable panel reads settings only, with Windows and VOICEVOX available", async () => {
  const ui = panel({ enabled: false });
  await ui.settle();
  assert.deepEqual(ui.calls, [["GET", "one" + endpoint]]);
  assert.match(ui.text(), /仅字幕/);
  assert.match(ui.text(), /Windows/);
  assert.match(ui.text(), /VOICEVOX/);
  assert.equal(ui.played, 0);
  await ui.click("data-provider", "voicevox");
  assert.deepEqual(ui.calls.slice(1), [["GET", "one" + endpoint + "/catalog?provider=voicevox"]]);
  assert.match(ui.text(), /仅字幕/);
  assert.equal(ui.played, 0);
});

test("preview and failed apply keep captions, successful Windows choice is reflected on reload", async () => {
  const ui = panel({ enabled: false });
  await ui.settle();
  await ui.click("data-provider", "windows");
  await ui.click("className", "ghost-btn");
  assert.equal(ui.played, 1);
  assert.match(ui.text(), /仅字幕/);
  ui.fail = true;
  await ui.click("className", "primary-btn voice-apply");
  assert.match(ui.text(), /测试验证失败/);
  assert.match(ui.text(), /仅字幕/);
  ui.fail = false;
  await ui.click("className", "primary-btn voice-apply");
  assert.match(ui.text(), /已启用/);
  assert.doesNotMatch(ui.text(), /仅字幕/);
  assert.equal(ui.initial.current.provider, "windows");
  assert.equal(ui.initial.current.voice, "local-zh");
  const restart = panel(ui.initial);
  await restart.settle();
  assert.match(restart.text(), /晴天/);
  assert.ok([...ui.calls, ...restart.calls].every(([, url]) => !url.includes("voicevox")));
});

test("existing settings without the flag remain enabled, switching to a fresh backend does not probe it", async () => {
  const ui = panel({});
  await ui.settle();
  assert.match(ui.text(), /已启用/);
  assert.ok(ui.calls[1][1].endsWith("provider=voicevox"));
  ui.initial = { enabled: false };
  await ui.switchBase("two");
  assert.deepEqual(ui.calls.slice(2), [["GET", "two" + endpoint]]);
  assert.match(ui.text(), /仅字幕/);
});
