"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

function setup(getDisplayMedia, grabFrame, confirm, overrides = {}) {
  const src = fs.readFileSync(path.join(__dirname, "../src/services/screenWatcher.ts"), "utf8");
  const { outputText } = ts.transpileModule(src, {
    compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.CommonJS },
  });
  const exports = {};
  const window = { confirm, setTimeout(cb, ms) { if (ms < 1000) queueMicrotask(cb); }, clearTimeout() {}, setInterval: () => 42, clearInterval() {},
    ImageCapture: class { grabFrame() { return grabFrame(); } }, ...overrides };
  vm.runInNewContext(outputText, { exports, window, navigator: { mediaDevices: { getDisplayMedia } },
    document: { createElement() { assert.fail("cancelled frame must not be drawn"); } }, console });
  return new exports.ScreenWatcher();
}

function screen() {
  const track = { readyState: "live", stop() { this.readyState = "ended"; } };
  return { getVideoTracks: () => [track], getTracks: () => [track], track };
}

test("a delayed permission grant cannot resume sharing after disconnection", async () => {
  let resolve;
  const media = screen();
  const watcher = setup(() => new Promise((r) => { resolve = r; }));
  const states = [];
  const start = watcher.start(() => {}, (on) => states.push(on));
  watcher.stop();
  resolve(media);
  assert.equal(await start, false);
  assert.equal(watcher.isOn(), false);
  assert.equal(media.track.readyState, "ended");
  assert.deepEqual(states, [false]);
});

test("a frame that finishes after stop and restart never enters the next session", async () => {
  let resolve, closed = false;
  const watcher = setup(async () => screen(), () => new Promise((r) => { resolve = r; }));
  await watcher.start(() => {}, () => {});
  const frame = watcher.captureFrame();
  watcher.stop();
  await watcher.start(() => {}, () => {});
  resolve({ close() { closed = true; } });
  assert.equal(await frame, null);
  assert.equal(closed, true);
  assert.equal(watcher.isOn(), true);
});

test("the owner's current chat invitation starts directly and a stale socket cannot capture", async () => {
  const stream = screen();
  const watcher = setup(async () => stream, null, () => assert.fail("unexpected extra prompt"));
  let calls = 0, ready;
  const start = () => { calls++; ready = watcher.start(() => {}, () => {}); };
  watcher.requestFromChat(() => false, start);
  assert.equal(calls, 0);
  watcher.requestFromChat(() => true, start);
  assert.equal(await ready, true);
  watcher.requestFromChat(() => true, start);
  assert.equal(calls, 1);
  watcher.stop();
  assert.equal(stream.track.readyState, "ended");
});

test("reject a missing desktop track rather than announcing capture", async () => {
  const w=setup(async()=>({getTracks:()=>[], getVideoTracks:()=>[]}));
  const states=[];
  assert.equal(await w.start(()=>{},on=>states.push(on)), false);
  assert.deepEqual(states,[false]);
  assert.equal(w.isOn(),false);
});

test("the first frame is tied to the active capture and does not reopen a live stream", async () => {
  const w=setup(async()=>screen());
  let calls=0;
  await w.start(()=>{},()=>{});
  w.requestFromChat(()=>true,()=>{calls++;},true);
  assert.equal(calls,1);
  const frame={dataUrl:"data:image/jpeg;base64,AA==",changed:true};
  let attempts=0;
  w.captureFrame=async width=>{assert.equal(width,1280);return ++attempts===1 ? null : frame;};
  assert.equal(await w.firstFrame(),frame);
  assert.equal(attempts,2);
  w.captureFrame=async()=>{w.stop();return frame;};
  assert.equal(await w.firstFrame(),null);
  w.stop();
});

test("an unresponsive frame never blocks an owner command and the live state can resync", async () => {
  const w = setup(async () => screen());
  const states = [];
  await w.start(() => {}, value => states.push(value));
  w.captureFrame = () => new Promise(() => {});
  assert.equal(await w.inputFrame(), null);
  await w.start(() => {}, value => states.push(value));
  w.stop();
  assert.deepEqual(states, [true, true, false]);
});

test("a revoked stream is never reported closed while a capture track remains live", async () => {
  const media = screen();
  let attempts = 0;
  media.track.stop = () => { attempts++; throw new Error("driver busy"); };
  const watcher = setup(async () => media);
  await watcher.start(() => {}, () => {});
  watcher.stop();
  assert.equal(watcher.isOn(), false);
  assert.equal(await watcher.inputFrame(), null);
  assert.equal(await watcher.confirmStopped(), false);
  assert.ok(attempts >= 2);
  media.track.stop = function () { this.readyState = "ended"; };
  assert.equal(await watcher.confirmStopped(), true);
  assert.equal(media.track.readyState, "ended");
});

test("a pending grant or a newer capture cannot satisfy an earlier stop", async () => {
  let grant;
  const media = screen();
  const watcher = setup(() => new Promise(resolve => { grant = resolve; }));
  const start = watcher.start(() => {}, () => {});
  watcher.stop();
  assert.equal(await watcher.confirmStopped(), false);
  grant(media);
  assert.equal(await start, false);
  assert.equal(media.track.readyState, "ended");
  assert.equal(await watcher.confirmStopped(), true);
  const next = watcher.start(() => {}, () => {});
  grant(screen());
  assert.equal(await next, true);
  assert.equal(await watcher.confirmStopped(), false);
  watcher.stop();
});

test("stop cancels an in-flight source picker before any device opens", async () => {
  let selected;
  const watcher = setup(() => assert.fail("late capture"), null, null, {
    petApi: { getScreenSourceId: () => new Promise(resolve => { selected = resolve; }) },
  });
  const states = [];
  const opening = watcher.start(() => {}, value => states.push(value));
  assert.equal(watcher.isStarting(), true);
  watcher.stop();
  assert.equal(watcher.isStarting(), false);
  selected("screen:synthetic");
  assert.equal(await opening, false);
  assert.equal(await watcher.confirmStopped(), true);
  assert.deepEqual(states, [false]);
});

test("manual stop retries a failed track without touching a newer stream", async () => {
  const first = screen(), second = screen();
  const queue = [first, second], retries = [];
  let attempts = 0;
  first.track.stop = function () {
    if (++attempts === 1) throw new Error("temporary driver failure");
    this.readyState = "ended";
  };
  const watcher = setup(async () => queue.shift(), null, null, {
    setTimeout(fn, ms) { if (ms < 1000) retries.push(fn); },
  });
  await watcher.start(() => {}, () => {});
  const oldEnd = first.track.onended;
  watcher.stop();
  assert.equal(first.track.readyState, "live");
  await watcher.start(() => {}, () => {});
  oldEnd();
  retries.shift()();
  await Promise.resolve();
  assert.equal(first.track.readyState, "ended");
  assert.equal(second.track.readyState, "live");
  assert.equal(watcher.isOn(), true);
  watcher.stop();
});

test("sampling every six seconds skips overlapping captures and expired callbacks", async () => {
  const timers = [], intervals = [], delivered = [], pulls = [];
  const watcher = setup(async () => screen(), null, null, {
    setTimeout(fn, ms) { timers.push({fn, ms}); },
    setInterval(fn, ms) { intervals.push({fn, ms}); return intervals.length; },
  });
  watcher.captureFrame = (...params) => new Promise(resolve => pulls.push({params, resolve}));
  await watcher.start(f => delivered.push(f), () => {});
  assert.equal(timers[0].ms, 2000);
  assert.equal(intervals[0].ms, 6000);
  timers[0].fn();
  intervals[0].fn();
  assert.equal(pulls.length, 1);
  assert.deepEqual(pulls[0].params, [896, .74, true]);
  watcher.stop();
  await watcher.start(f => delivered.push(f), () => {});
  intervals[0].fn();
  assert.equal(pulls.length, 1);
  intervals[1].fn();
  pulls[0].resolve("expired");
  await new Promise(resolve => setImmediate(resolve));
  intervals[1].fn();
  assert.equal(pulls.length, 2);
  assert.deepEqual(delivered, []);
  pulls[1].resolve("fresh");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(delivered, ["fresh"]);
  intervals[1].fn();
  assert.equal(pulls.length, 3);
  watcher.stop();
  pulls[2].resolve("late");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(delivered, ["fresh"]);
});

test("concurrent owner utterances leave in order even if screenshots finish in reverse", async () => {
  const pulls = [], delivered = [];
  const watcher = setup(async () => screen(), null, null, { setTimeout() {} });
  watcher.captureFrame = () => new Promise(resolve => pulls.push(resolve));
  await watcher.start(() => {}, () => {});
  const first = watcher.inputFrame().then(frame => delivered.push(frame));
  const second = watcher.inputFrame().then(frame => delivered.push(frame));
  pulls[1]("second");
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(delivered, []);
  pulls[0]("first");
  await Promise.all([first, second]);
  assert.deepEqual(delivered, ["first", "second"]);
  watcher.stop();
});
