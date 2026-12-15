"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");

let now;
function load(name, stubs = {}) {
  const text = fs.readFileSync(require.resolve("../src/" + name + ".ts"), "utf8");
  const lib = {};
  vm.runInNewContext(ts.transpileModule(text, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText, { exports: lib, performance: { now: () => now }, ...stubs });
  return lib;
}
const { MusicDance } = load("services/musicDance");
const { attachStarCat, supportsStarBeat, lineReaction } = load("services/starCat");
const player = { active: true, source: "player", ttl_ms: 3000 };
const watch = { ...player, source: "watch" };
const full = {
  name: "StarCat_Reactions", reactionProfile: "starcat",
  expressionOverrides: Array.from({ length: 14 }, () => ({})),
  motionGroups: ["Idle", "Pastime", "StarBeat", "TapHead", "Wave", "Think"],
};

test("music defaults on, an explicit opt-out survives a reload and mic migration", () => {
  let raw;
  const config = load("services/config", {
    window: {}, localStorage: { getItem: () => raw, setItem: (_, value) => { raw = value; } },
  });
  assert.equal(config.loadSettings().musicDance, true);
  raw = JSON.stringify({ musicDance: false, soundReactions: true });
  assert.equal("soundReactions" in config.loadSettings(), false);
  assert.equal(config.loadSettings().musicDance, false);
  assert.equal(config.loadSettings().musicDance, false);
});

test("subscribe once per connection or opt-in and never reuse a previous song on reconnect", () => {
  now = 0;
  const gate = new MusicDance(), messages = [];
  const send = m => messages.push([m.type, m.enabled]);
  gate.connect(send);
  gate.receive(player);
  assert.equal(gate.playing(), false);
  gate.enable(true); gate.enable(true);
  gate.receive(player);
  assert.equal(gate.playing(), true);
  gate.disconnect();
  gate.receive(player);
  gate.connect(send);
  assert.equal(gate.playing(), false);
  gate.receive(player); gate.enable(false);
  assert.equal(gate.playing(), false);
  gate.disconnect(); gate.connect(send);
  assert.deepEqual(messages, [true, true, false].map(v => ["music-dance-toggle", v]));
});

test("first turn starts after 350 ms, later turns start 9–14 s apart, including after reconnect", () => {
  for (const random of [0, 0.5, 0.9999]) {
    now = 0;
    const { MusicDance } = load("services/musicDance", { Math: Object.assign(Object.create(Math), { random: () => random }) });
    const gate = new MusicDance();
    gate.enable(true); gate.connect(() => {});
    gate.receive(player);
    now = 349;
    assert.equal(gate.begin(), false);
    now = 350;
    assert.equal(gate.begin(), true);
    gate.receive({ active: false });
    assert.equal(gate.playing(), false);
    gate.disconnect(); gate.connect(() => {});
    const due = 350 + 9000 + 5000 * random;
    for (now = 500; now < due; now += 1000) {
      gate.receive(player);
      assert.equal(gate.begin(), false);
    }
    now = due;
    assert.equal(gate.begin(), true);
    assert.equal(gate.begin(), false);
    now += 3000;
    assert.equal(gate.playing(), false);
  }
});

test("old watch messages, generic audio and invalid leases cannot start a dance", () => {
  now = 0;
  const gate = new MusicDance();
  gate.enable(true); gate.connect(() => {});
  gate.receive({ ...player, ttl_ms: 99000 });
  assert.equal(gate.playing(), true);
  now = 3000;
  assert.equal(gate.playing(), false);
  for (const message of [watch, { ...player, source: "meter" }, { ...player, source: "microphone" },
      { ...player, source: "" }, { ...player, active: "yes" },
      ...[0, -1, NaN, Infinity, undefined, "9000"].map(ttl_ms => ({ ...player, ttl_ms }))]) {
    gate.receive(message);
    assert.equal(gate.playing(), false);
  }
});

test("happy subtitles can change expression without starting the music animation", () => {
  for (const [line, face] of [["太棒了！", undefined], ["すごいね", 0], ["", 6]]) {
    const cue = lineReaction(line, face);
    assert.equal(cue.face, 6);
    assert.equal(cue.group, undefined);
  }
});

function actor(info = full) {
  now = 0;
  const handlers = {}, gestures = [];
  const on = (key, fn) => { handlers[key] = fn; };
  const model = {
    internalModel: { on, motionManager: { on } },
    motion: async name => { gestures.push(name); handlers.motionStart(name); return true; },
    stopMotions() { gestures.push("stop"); handlers.motionFinish(); },
  };
  const api = attachStarCat(model, { getModel: () => ({ drawables: { ids: [] } }),
    getDrawableOpacity: () => 0, getDrawableDynamicFlagIsVisible: () => false }, info);
  const music = new MusicDance();
  music.enable(true); music.connect(() => {});
  const tick = (elapsed, busy = false) => { now += elapsed; api.activity(false, busy, false, music); };
  return { api, gestures, tick, music, finish: handlers.motionFinish };
}

test("only the original full outfit can automatically play the StarBeat file", () => {
  assert.equal(supportsStarBeat(full), true);
  for (const mismatch of [{ name: "jikimao" }, { name: "other" }, { imported: true },
      { reactionProfile: undefined }, { motionGroups: ["Idle"] }, { expressionOverrides: [] }]) {
    const info = { ...full, ...mismatch };
    assert.equal(supportsStarBeat(info), false);
    const { gestures, tick, music } = actor(info);
    music.receive(player); tick(2400);
    assert.deepEqual(gestures, []);
  }
});

test("music can interrupt a long ambient idle, never a manual touch or studio action", () => {
  const { api, gestures, tick, music } = actor();
  tick(11000);
  music.receive(player); tick(1200);
  assert.deepEqual(gestures, ["Pastime", "StarBeat"]);
  for (const action of [() => api.touch("star"), () => api.preview("StarBeat")]) {
    action();
    music.receive({ active: false });
    tick(1500);
    assert.equal(gestures.at(-1), "StarBeat");
  }
});

test("a full outfit finishes the 6.6 s gesture before starting its next turn", () => {
  const { gestures, tick, music, finish } = actor();
  tick(1500); // Already idle when the first player signal arrives.
  music.receive(player);
  tick(349);
  assert.deepEqual(gestures, []);
  tick(1);
  assert.deepEqual(gestures, ["StarBeat"]);
  for (let elapsed = 100; elapsed <= 14_000; elapsed += 100) {
    if (elapsed % 1500 === 0) music.receive(player);
    tick(100);
    if (elapsed === 6600) finish();
    if (elapsed < 9000) assert.equal(gestures.length, 1);
  }
  assert.deepEqual(gestures, ["StarBeat", "StarBeat"]);
});

test("stop, silence timeout, speech, dragging and head pats all take priority", () => {
  for (const how of ["pause", "ttl", "speech", "drag", "head", "busy", "off"]) {
    const { api, gestures, tick, music } = actor();
    music.receive(player); tick(1200);
    assert.deepEqual(gestures, ["StarBeat"]);
    if (how === "pause") music.receive({ active: false });
    if (how === "off") music.enable(false);
    if (how === "speech") api.line(0, "嗯", true, false);
    if (how === "drag") api.drag(true);
    if (how === "head") api.touch("head");
    tick(how === "ttl" ? 11500 : 100, how === "busy");
    assert.equal(gestures.at(-1), how === "head" ? "TapHead" : "stop", how);
  }
});

test("the lightweight outfit gently sways, yields to dialogue and settles on pause", () => {
  const root = () => ({ draw(frame, turn, shift) { this.pose = [frame, turn, shift]; } });
  now = 0;
  const next = [];
  const { animateCat } = load("components/orbit/orbit", {
    require: () => ({ createSprite: host => host }), requestAnimationFrame: fn => next.push(fn),
    matchMedia: () => ({ matches: false }),
  });
  const music = new MusicDance();
  music.enable(true); music.connect(() => {}); music.receive(player);
  const a = root(), b = root();
  const cat = animateCat(a, () => false, () => music);
  animateCat(b, () => false);
  const advance = () => { now += 50; next.splice(0).forEach(step => step(now)); };
  cat.speak(0, "", true);
  for (let i=0; i<30; i++) advance();
  assert.deepEqual(a.pose, b.pose);
  music.receive(player);
  cat.quiet();
  for (let i=0; i<40; i++) advance();
  assert.notDeepEqual(a.pose, b.pose);
  music.receive({ active: false });
  for (let i=0; i<15; i++) advance();
  assert.deepEqual(a.pose, b.pose);
});
