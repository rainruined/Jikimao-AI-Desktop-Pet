"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function setup() {
  const source = fs.readFileSync(require.resolve("../src/services/voiceInput.ts"), "utf8");
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  });
  const api = {};
  vm.runInNewContext(outputText, { exports: api, URL });
  const input = api.voiceInput;
  const state = { socket: { url: "ws://127.0.0.1:12493/client-ws" }, updates: 0 };
  const unbind = input.bind(() => state.socket, () => state.updates++);
  return { input, state, unbind, SpeechInterrupt: api.SpeechInterrupt };
}

test("only utterances beginning and ending within the same enrollment reach the collector", () => {
  const { input, state } = setup();
  assert.equal(input.beginUtterance(), false);
  assert.equal(input.endUtterance(), undefined);
  input.beginUtterance();
  assert.equal(input.hold(), true);
  assert.equal(input.endUtterance(), null);
  assert.equal(input.beginUtterance(), true);
  input.arm("approved");
  assert.equal(input.endUtterance(), null);
  assert.equal(input.beginUtterance(), true);
  assert.equal(input.endUtterance(), "approved");
  assert.equal(input.hold(), false);
  input.saved();
  input.release();
  assert.equal(state.updates, 1);
  assert.equal(input.beginUtterance(), false);
  assert.equal(input.endUtterance(), undefined);
});

test("cancelling mid-sentence discards the recording instead of starting an ordinary conversation", () => {
  const { input } = setup();
  input.hold();
  input.arm("approved");
  input.beginUtterance();
  input.release();
  assert.equal(input.endUtterance(), null);
  input.hold();
  input.arm("old");
  input.beginUtterance();
  input.release();
  input.hold();
  input.arm("new");
  assert.equal(input.endUtterance(), null);
});

test("registration cannot start with a closed mic or cross a reconnect", () => {
  const { input, state, unbind } = setup();
  state.socket = null;
  assert.equal(input.hold(), false);
  state.socket = { url: "wss://127.0.0.1.example.invalid/client-ws" };
  assert.equal(input.hold(), false);
  state.socket = { url: "ws://localhost:12493/client-ws" };
  assert.equal(input.hold(), true);
  input.arm("approved");
  input.beginUtterance();
  state.socket = { url: "ws://localhost:12493/client-ws" };
  assert.equal(input.ready(), false);
  assert.equal(input.endUtterance(), null);
  unbind();
  assert.equal(input.hold(), false);
  input.saved();
  assert.equal(state.updates, 0);
});

test("awaiting final confirmation does not send additional samples or trigger chat", () => {
  const { input } = setup();
  input.hold();
  input.arm("approved");
  input.beginUtterance();
  input.arm();
  assert.equal(input.endUtterance(), null);
  assert.equal(input.beginUtterance(), true);
  assert.equal(input.endUtterance(), null);
  input.release();
});

test("speaker confirmation never crosses mute, watch, old turn or enrollment", () => {
  const {input, SpeechInterrupt} = setup();
  const gate = new SpeechInterrupt();
  assert.equal(input.canProbe(), true);
  input.hold();
  input.beginUtterance();
  input.release();
  assert.equal(input.canProbe(), false);
  assert.equal(input.endUtterance(), null);
  const one = gate.request(true);
  assert.equal(gate.request(true), undefined);
  gate.invalidate();
  assert.equal(gate.accept(one, true, true), false);
  assert.equal(gate.accept(gate.request(true), false, true), false);
  assert.equal(gate.accept(gate.request(true), true, false), false);
  const old = gate.request(false);
  gate.beginTurn();
  const current = gate.request(false);
  assert.equal(gate.accept(old, false, true), false);
  assert.equal(gate.accept(current, false, true), true);
  gate.stopTurn();
  assert.equal(gate.acceptsAudio(), false);
  assert.equal(gate.request(false), undefined);
  gate.beginTurn();
  assert.equal(gate.acceptsAudio(), true);
});
