"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function service(name) {
  const source = fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8");
  const lib = {};
  vm.runInNewContext(ts.transpileModule(source, {
    compilerOptions: {target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS},
  }).outputText, {exports: lib});
  return lib;
}

const { attachGrokLipSync } = service("grokLipSync");
const { bindingFor } = service("studio");

test("speech animates a painted mouth without hiding tears and restores the expression on interruption", () => {
  const ids = ["Mouth_Lip_Open", "Mouth_Teeth", "Mouth_Tongue", "Mouth_Cavity", "Mouth_Closed",
    "Lip_Cry", "Lip_Defiant", "Mouth_Smirk_Fang", "Mouth_Pout", "Tear_Pool_R"];
  const events = {}, params = {};
  const rig = {internalModel: {on: (e, fn) => { events[e] = fn; }}};
  const core = {
    getModel: () => ({drawables: {ids}}),
    getDrawableOpacity: i => i === 5 || i === 9 ? .9 : 0,
    getDrawableDynamicFlagIsVisible: i => i === 5 || i === 9,
    setParameterValueById: (id, v) => { params[id] = v; },
  };
  let volume = 0;
  const voice = attachGrokLipSync(rig, core, () => volume);
  const visible = () => ids.filter((_, i) => core.getDrawableDynamicFlagIsVisible(i) && core.getDrawableOpacity(i) > 0);
  events.beforeModelUpdate();
  assert.deepEqual(visible(), ["Lip_Cry", "Tear_Pool_R"]);
  voice(true);
  events.beforeModelUpdate();
  assert.deepEqual(visible(), ["Mouth_Closed", "Tear_Pool_R"]);
  volume = .95;
  events.beforeModelUpdate();
  assert.deepEqual(visible(), [...ids.slice(0, 4), "Tear_Pool_R"]);
  assert.deepEqual(params, {ParamLip: 0, ParamMouthOpenY: 1});
  voice(false);
  assert.deepEqual(visible(), ["Lip_Cry", "Tear_Pool_R"]);
  assert.equal(core.getDrawableOpacity(5), .9);
});

test("other mesh sets keep their own mouth controls", () => {
  const core = {getModel: () => ({drawables: {ids: ["Mouth_Closed"]}})};
  assert.equal(attachGrokLipSync({}, core, () => 1), null);
});

test("the studio sends only moods that can be edited in the common controls", () => {
  const draft = bindingFor({name:"rig", label:"test", emotionMap:{joy: 17, anger:14, wink_r:4, constructor:6}});
  assert.deepEqual({...draft.emotions}, {joy:17, anger:14});
});
