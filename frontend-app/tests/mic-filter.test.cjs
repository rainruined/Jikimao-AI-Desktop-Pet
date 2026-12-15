"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function microphone() {
  const track = { stops: 0, stop() { this.stops++; } };
  return { track, getTracks: () => [track] };
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

const settle = () => new Promise(resolve => setImmediate(resolve));

function fakeInput({ getUserMedia, create } = {}) {
  const source = fs.readFileSync(require.resolve("../src/services/vadMic.ts"), "utf8");
  const {outputText} = ts.transpileModule(source, {
    compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS},
  });
  const exports = {};
  const engine = { setOptions(opts) { this.options = opts; }, start() {}, pause() {}, destroy() { this.destroyed = true; } };
  const device = microphone();
  const navigator = { mediaDevices: { getUserMedia: getUserMedia ?? (async () => device) } };
  const MicVAD = { async new(options) { engine.callbacks = options; return create ? create(options) : engine; } };
  vm.runInNewContext(outputText, { exports, require() { return {MicVAD}; }, navigator, console: {error() {}} });
  const state = {protected: true, interrupted: 0, clips: 0};
  const controller = new exports.VadMicController({
    positiveSpeechThreshold: 55, negativeSpeechThreshold: 35, redemptionFrames: 36,
    waitForSpeakerCheck: () => state.protected,
    onSpeechRealStart() { state.interrupted++; },
    onSpeechEnd() { state.clips++; },
  });
  return {engine, controller, state, device};
}

test("changing VAD after startup updates the live processor with a valid release threshold", async () => {
  const {engine, controller} = fakeInput();
  const ready = controller.start();
  controller.updateOptions({positiveSpeechThreshold: 70});
  assert.ok(await ready);
  assert.equal(engine.options.positiveSpeechThreshold, .7);
  controller.updateOptions({positiveSpeechThreshold: 25});
  assert.equal(engine.options.positiveSpeechThreshold, .25);
  assert.equal(engine.options.negativeSpeechThreshold, .2);
  controller.updateOptions({positiveSpeechThreshold: 60});
  assert.equal(engine.options.negativeSpeechThreshold, .35);
  assert.equal(engine.options.redemptionFrames, 36);
});

test("the frontend waits for the speaker check before interrupting, guest mode remains available", async () => {
  const {engine, controller, state} = fakeInput();
  await controller.start();
  engine.callbacks.onSpeechRealStart();
  engine.callbacks.onSpeechEnd(new Float32Array(512));
  assert.equal(state.interrupted, 0);
  assert.equal(state.clips, 1);
  state.protected = false;
  engine.callbacks.onSpeechRealStart();
  assert.equal(state.interrupted, 1);
});

test("launch enables the mic and migrates the old forced-off value exactly once", () => {
  const source = fs.readFileSync(require.resolve("../src/services/config.ts"), "utf8");
  const {outputText} = ts.transpileModule(source, {
    compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS},
  });
  let data = null;
  const localStorage = {getItem() {return data;}, setItem(k, v) {data = v;}};
  const exports = {};
  vm.runInNewContext(outputText, {exports, window: {petApi: {previewMode: true}}, localStorage});
  assert.equal(exports.loadSettings().autoStartMic, true);
  data = JSON.stringify({autoStartMic:false, voiceMargin:0.10, positiveSpeechThreshold:67, volume:0.4});
  const prefs = exports.loadSettings();
  assert.equal(prefs.autoStartMic, true);
  assert.equal(prefs.voiceMargin, 0.10);
  assert.equal(prefs.positiveSpeechThreshold, 67);
  assert.equal(prefs.volume, 0.4);
  exports.saveSettings({...prefs, autoStartMic:false});
  assert.equal(exports.loadSettings().autoStartMic, false);
});

test("overlapping requests share one permission prompt and mute stops the stream during model load", async () => {
  const load = deferred();
  const old = microphone(), current = microphone();
  const stale = { start() { assert.fail("stale VAD started"); }, destroy() { this.destroyed = true; } };
  let requests = 0;
  const {engine, controller, state} = fakeInput({
    getUserMedia: async () => ++requests === 1 ? old : current,
    create: ({stream}) => stream === old ? load.promise : engine,
  });
  const pending = controller.start();
  assert.equal(controller.start(), pending);
  await settle();
  assert.equal(requests, 1);
  const callbacks = engine.callbacks;
  assert.equal(callbacks.stream, old);
  controller.stop();
  assert.equal(old.track.stops, 1);
  assert.equal(await pending, false);
  assert.equal(controller.isRunning(), false);
  assert.equal(controller.isStarting(), false);
  assert.ok(await controller.start());
  load.resolve(stale);
  await settle();
  assert.equal(stale.destroyed, true);
  callbacks.onSpeechEnd(new Float32Array(128));
  assert.equal(state.clips, 0);
  assert.equal(controller.isRunning(), true);
  assert.equal(current.track.stops, 0);
  controller.stop();
  controller.stop();
  assert.equal(current.track.stops, 1);
  assert.equal(old.track.stops, 1);
  assert.equal(engine.destroyed, true);
  assert.equal(controller.isRunning(), false);
});

test("a cancelled permission grant is released without constructing a detector or affecting the retry", async () => {
  const grant = deferred();
  const old = microphone(), current = microphone();
  let requests = 0;
  const starts = [];
  const {controller, engine} = fakeInput({
    getUserMedia(options) {
      assert.deepEqual(JSON.parse(JSON.stringify(options)), {audio: {
        channelCount: 1, echoCancellation: true, autoGainControl: true, noiseSuppression: true,
      }});
      return ++requests === 1 ? grant.promise : Promise.resolve(current);
    },
    create: ({stream}) => { starts.push(stream); return engine; },
  });
  const waiting = controller.start();
  const retry = controller.restart();
  assert.equal(await waiting, false);
  assert.equal(await retry, true);
  grant.resolve(old);
  await settle();
  assert.deepEqual(starts, [current]);
  assert.equal(old.track.stops, 1);
  assert.equal(controller.isRunning(), true);
  assert.equal(current.track.stops, 0);
  controller.stop();
  assert.equal(current.track.stops, 1);
});

test("permission errors and failed model loads release all tracks and allow retry", async () => {
  const broken = microphone(), extra = microphone(), good = microphone();
  broken.getTracks = () => [broken.track, extra.track];
  let calls = 0;
  const {controller, engine} = fakeInput({
    getUserMedia() {
      if (++calls === 1) throw new Error("no media devices");
      if (calls === 2) return Promise.reject(new Error("permission denied"));
      return Promise.resolve(calls === 3 ? broken : good);
    },
    create: ({stream}) => {
      if (stream === broken) throw new Error("failed model");
      return engine;
    },
  });
  for (let i = 0; i < 3; ++i) {
    assert.equal(await controller.start(), false);
    assert.equal(controller.isRunning(), false);
    assert.equal(controller.isStarting(), false);
  }
  assert.equal(broken.track.stops, 1);
  assert.equal(extra.track.stops, 1);
  assert.equal(await controller.start(), true);
  assert.equal(good.track.stops, 0);
  controller.stop();
  assert.equal(good.track.stops, 1);
});

test("failed detection startup closes the stream even when detector cleanup throws", async () => {
  const {engine, controller, device} = fakeInput();
  engine.start = () => { throw new Error("worklet unavailable"); };
  engine.destroy = () => { throw new Error("already detached"); };
  assert.equal(await controller.start(), false);
  assert.equal(controller.isStarting(), false);
  assert.equal(device.track.stops, 1);
});

test("a late rejection cannot cancel a concurrent retry or start another permission prompt", async () => {
  const first = deferred(), second = deferred();
  const fresh = microphone();
  let calls = 0;
  const {controller} = fakeInput({ getUserMedia: () => ++calls === 1 ? first.promise : second.promise });
  const waiting = controller.start();
  controller.stop();
  const retry = controller.start();
  first.reject(new Error("permission denied"));
  await settle();
  assert.equal(await waiting, false);
  assert.equal(controller.isStarting(), true);
  assert.equal(controller.start(), retry);
  assert.equal(calls, 2);
  second.resolve(fresh);
  assert.equal(await retry, true);
  controller.stop();
  assert.equal(fresh.track.stops, 1);
});

test("speaker probes precede the trailing silence, stay bounded and never trim the real turn", async () => {
  const {engine, controller, state} = fakeInput();
  const clips = [];
  let full = null;
  controller.updateOptions({onSpeechProbe: s => clips.push(s), onSpeechEnd: s => { full = s; }});
  await controller.start();
  const cb = engine.callbacks;
  for (let i = 0; i < 55; ++i) {
    cb.onFrameProcessed({isSpeech:.91}, new Float32Array(512).fill(i));
    if (!i) cb.onSpeechStart();
    if (i === 8) cb.onSpeechRealStart();
    if (i < 8) assert.equal(clips.length, 0);
    if (i === 8) assert.equal(clips[0].length, 4608);
  }
  assert.deepEqual(clips.map(s => s.length / 512), [9,18,36,36]);
  assert.equal(clips.at(-1)[0], 18);
  assert.equal(state.interrupted, 0);
  const original = new Float32Array(72000);
  cb.onSpeechEnd(original);
  assert.equal(full, original);
  controller.stop();
  cb.onSpeechRealStart();
  assert.equal(clips.length, 4);
});

test("late cancellation cannot drain the next spoken line", async () => {
  const source = fs.readFileSync(require.resolve("../src/services/audioPlayer.ts"), "utf8");
  const {outputText} = ts.transpileModule(source, {
    compilerOptions: {target:ts.ScriptTarget.ES2020, module:ts.ModuleKind.CommonJS},
  });
  const exports = {}, elements = [], lines = [];
  class Audio {
    constructor(src) { this.src = src; elements.push(this); }
    removeAttribute(key) { if (key === "src") delete this.src; }
    load() { this.released = !("src" in this) && this.paused && !this.onended && !this.onerror; }
    play() { return Promise.resolve(); }
    pause() { this.paused = true; }
  }
  vm.runInNewContext(outputText, {exports, Audio, URL, Blob, atob});
  const player = new exports.AudioQueuePlayer({
    onPlayStart(p) { lines.push(p.id); }, onVolume() {}, onQueueEmpty() {},
  });
  const say = id => player.enqueue({id, audio:"AA==", volumes:[]});
  say("interrupted");
  say("old-queue");
  const lateEnd = elements[0].onended;
  player.stopAll();
  assert.equal(elements[0].paused, true);
  assert.equal(elements[0].released, true);
  say("new");
  lateEnd();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(lines, ["interrupted", "new"]);
  assert.equal(player.isBusy(), true);
  say("following");
  elements[1].onended();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(elements[1].released, true);
  assert.deepEqual(lines, ["interrupted", "new", "following"]);
  elements[2].onended();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(elements[2].released, true);
  assert.equal(player.isBusy(), false);
  player.stopAll();
});
