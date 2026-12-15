"use strict";
// Run App's actual socket, tray, text and microphone callbacks with in-memory devices.
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const ts = require("typescript");
const { outputText } = ts.transpileModule(fs.readFileSync(require.resolve("../src/App.tsx"), "utf8"), {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX },
});

function service(name) {
  const code = ts.transpileModule(fs.readFileSync(require.resolve("../src/services/" + name + ".ts"), "utf8"), {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS },
  }).outputText;
  return (imports = {}) => {
    const exports = {};
    const navigator = { mediaDevices: { async getUserMedia() {
      return { getTracks: () => [{ stop() {} }] };
    } } };
    vm.runInNewContext(code, { exports, performance, URL, Math, navigator, require: key => imports[key] });
    return exports;
  };
}
const music = service("musicDance")();
const voice = service("voiceInput");
const microphone = service("vadMic");

function desktop({ portable = true, autoStartMic = true, sound = false,
                   storage = new Map([["jikimao.welcome.v1", "done"]]),
                   backendHttpUrl = "http://127.0.0.1:20000",
                   backendWsUrl = "ws://127.0.0.1:20000/client-ws" } = {}) {
  const lib = {}, slots = [], effects = [], timers = new Map(), sent = [];
  const ui = { starts: 0, sent, now: 0 };
  let index = 0, seq = 0;
  const same = (a, b) => a && b && a.length === b.length && a.every((x, n) => Object.is(x, b[n]));
  const hooks = {
    default: { Component: class {}, lazy: () => "lazy" },
    useRef(value) { return slots[index++] ??= { current: value }; },
    useState(initial) {
      const i = index++;
      if (!(i in slots)) slots[i] = typeof initial === "function" ? initial() : initial;
      return [slots[i], next => { slots[i] = typeof next === "function" ? next(slots[i]) : next; }];
    },
    useCallback(fn, deps) {
      const i = index++;
      if (!same(slots[i]?.deps, deps)) slots[i] = { deps, fn };
      return slots[i].fn;
    },
    useEffect(run, deps) {
      const i = index++, prev = slots[i];
      if (same(prev?.deps, deps)) return;
      effects.push(() => {
        prev?.cleanup?.();
        slots[i] = { deps, cleanup: run() };
      });
    },
  };
  class Socket {
    static OPEN = 1;
    constructor(url) { ui.socket = this; this.url = url; this.readyState = 1; }
    send(text) { sent.push(JSON.parse(text)); }
    close() { this.readyState = 3; this.onclose(); }
  }
  class Vad {
    constructor(opts) { this.running = false; ui.callbacks = opts; }
    async start() { ui.starts++; this.running = true; return true; }
    isRunning() { return this.running; }
    isStarting() { return false; }
    stop() { this.running = false; }
    updateOptions() {}
  }
  const jsx = (type, props) => ({ type, props });
  const imports = {
    "./i18n": { t: s => s, isLanguage: () => false },
    react: hooks, "react/jsx-runtime": { jsx, jsxs: jsx },
    "./services/api": {
      fetchModels: async () => ({ models: [] }),
      switchLive2DModel: () => new Promise(resolve => { ui.finishSwitch = resolve; }),
    },
    "./services/musicDance": music,
    "./components/orbit/orbit": { isOrbit: info => info?.url === "builtin:orbit", hasCore: () => false },
    "./services/config": {
      saveSettings() {},
      loadSettings: () => ({ backendWsUrl, backendHttpUrl, autoStartMic, showFloatingPill: true, volume: 1, musicDance: true,
        ownerOnly: true, voiceMargin: 0.05 }),
    },
    "./services/screenWatcher": {
      ScreenWatcher: class {
        async start(_, change) {
          this.starting = true;
          await Promise.resolve();
          this.starting = false;
          this.change = change;
          this.on = true;
          change(true);
          return true;
        }
        stop() { this.on = false; this.change?.(false); }
        isOn() { return !!this.on; }
        isStarting() { return !!this.starting; }
        async confirmStopped() { return true; }
      },
    },
    "./services/voiceInput": {
      SpeechInterrupt: class { stopTurn() {} invalidate() {} beginTurn() {} },
      voiceInput: { bind(check) { ui.canEnroll = check; return () => {}; }, endUtterance: () => undefined },
    },
    "./services/vadMic": { VadMicController: Vad },
    "./services/audioPlayer": { AudioQueuePlayer: class { setVolume() {} stopAll() {} isBusy() { return !!ui.playing; } } },
  };
  if (sound) {
    // Only replace the hardware. Exercise the real VAD callbacks, local socket
    // restrictions and enrollment guard, without opening a capture device.
    imports["./services/voiceInput"] = voice();
    ui.voice = imports["./services/voiceInput"].voiceInput;
    imports["./services/vadMic"] = microphone({
      "@ricky0123/vad-web": { MicVAD: { async new(options) {
        ui.device = options;
        return { start() { ui.starts++; }, destroy() {}, setOptions() {} };
      } } },
    });
  }
  const events = { addEventListener() {}, removeEventListener() {} };
  const window = {
    ...events,
    localStorage: {
      getItem: key => storage.get(key) ?? null,
      setItem: (key, value) => storage.set(key, String(value)),
      removeItem: key => storage.delete(key),
    },
    petApi: {
      localPort: portable ? 20000 : undefined, setOverlayOpen() {}, updateComponentHover() {},
      onPetAction(cb) { ui.action = cb; return () => {}; },
    },
    setInterval() {}, clearInterval() {},
    setTimeout(fn, delay) { timers.set(++seq, { fn, delay }); return seq; },
    clearTimeout(id) { timers.delete(id); },
  };
  vm.runInNewContext(outputText, {
    exports: lib, window, document: events, matchMedia: () => ({ ...events, matches: false }), navigator: { platform: "Win32" }, WebSocket: Socket,
    performance: { now: () => ui.now },
    require: key => imports[key] ?? new Proxy({}, { get: (_, name) => name }),
  });
  const flatten = node => Array.isArray(node) ? node.flatMap(flatten)
    : node?.props ? [node, ...flatten(node.props.children)] : [];
  ui.view = name => {
    index = 0;
    const tree = lib.App();
    for (const run of effects.splice(0)) run();
    return flatten(tree).find(node => node.type === name)?.props;
  };
  ui.tick = async delay => {
    for (const [id, timer] of [...timers]) if (timer.delay === delay && timers.delete(id)) timer.fn();
    await Promise.resolve();
  };
  ui.message = data => ui.socket.onmessage({ data: JSON.stringify(data) });
  ui.view();
  ui.socket.onopen();
  return ui;
}

const unavailable = { type: "jikimao-mic-status", decision: "unavailable", reason: "runtime" };
const start = { type: "control", text: "start-mic" };
const config = { type: "set-model-and-conf", model_info: { name: "cat" } };

test("no mic before handshake or on a failed runtime, including tray, saved auto-start and enrollment", async () => {
  const ui = desktop();
  ui.view("FloatingPill").onToggleMic();
  assert.equal(ui.starts, 0);
  await ui.message({ ...config, asr_unavailable: "runtime" });
  const notice = ui.view("ComicBubble").notice;
  assert.match(notice.text, /Microsoft Visual C\+\+ x64/);
  await ui.message(unavailable);
  await ui.message(start);
  await ui.message({ type: "jikimao-mic-status", decision: "ready" });
  ui.action("toggle-mic");
  ui.view("FloatingPill").onToggleMic();
  await ui.tick(600);
  ui.callbacks.onSpeechEnd(new Float32Array([0.5]));
  assert.equal(ui.starts, 0);
  assert.equal(ui.canEnroll(), null);
  assert.equal(ui.view("ComicBubble").notice, notice);
  assert.equal(ui.view("BootSplash").connected, true);
  assert.equal(ui.view("FloatingPill").micOn, false);
  ui.action("open-panel");
  assert.match(ui.view("GlassPanel").micStatus, /本地语音识别不可用/);
  ui.view("BottomInputBar").onSendText("测试文字", false);
  assert.equal(ui.sent.filter(m => m.type.startsWith("mic-")).length, 0);
  assert.equal(ui.sent.at(-1).type, "text-input");
  assert.equal(ui.sent.at(-1).text, "测试文字");
});

test("missed initialization recovers once, reconnect keeps status without another automatic notice", async () => {
  const ui = desktop();
  const fallback = { type: "config-files", configs: [], asr_unavailable: "runtime" };
  await ui.message(fallback);
  await ui.message(fallback);
  assert.equal(ui.sent.filter(m => m.type === "request-init-config").length, 1);
  assert.match(ui.view("ComicBubble").notice.text, /仍可打字/);
  await ui.message({ ...config, asr_unavailable: "runtime" });
  ui.view("Live2DStage").onModelLoaded(true);
  assert.equal(ui.view("BootSplash").modelReady, true);
  ui.view("ComicBubble").onClose();
  ui.socket.close();
  await ui.tick(2500);
  ui.socket.onopen();
  await ui.message(unavailable);
  assert.equal(ui.view("ComicBubble").notice, null);
  ui.action("open-panel");
  assert.match(ui.view("GlassPanel").micStatus, /运行库/);
  assert.equal(ui.starts, 0);
});

test("model file failure cancels a pending timer and reports the right remedy", async () => {
  const ui = desktop();
  await ui.message(start);
  await ui.message({ ...unavailable, reason: "models" });
  await ui.tick(600);
  const text = ui.view("ComicBubble").notice.text;
  assert.match(text, /解压/);
  assert.doesNotMatch(text, /运行库/);
  assert.equal(ui.starts, 0);
});

test("healthy portable and developer connections honor saved mic settings", async () => {
  for (const portable of [false, true]) for (const autoStartMic of [false, true]) {
    const ui = desktop({ portable, autoStartMic });
    await ui.message(config);
    await ui.message({ type: "config-files", configs: [] });
    await ui.message(start);
    await ui.tick(600);
    assert.equal(ui.starts, Number(autoStartMic));
    assert.ok(!ui.sent.some(m => m.type === "request-init-config"));
    if (!autoStartMic) ui.action("toggle-mic");
    // Await the host Promise adopted by the separate VM realm.
    await new Promise(resolve => setImmediate(resolve));
    assert.equal(ui.view("FloatingPill").micOn, true, JSON.stringify({ portable, autoStartMic }));
    assert.equal(ui.starts, 1);
    ui.view("FloatingPill").onToggleMic();
    assert.equal(ui.view("FloatingPill").micOn, false);
  }
});

test("desktop subscribes after the outfit is ready and opt-out stops an active cue", async () => {
  const ui = desktop();
  await ui.message({type:"set-model-and-conf", model_info:{name:"jikimao_orbit",url:"builtin:orbit"}});
  const actions = () => ui.sent.filter(m => m.type === "music-dance-toggle").map(m => m.enabled);
  const stage = ui.view("Live2DStage");
  assert.deepEqual(actions(), []);
  stage.onModelLoaded(true);
  ui.view();
  assert.deepEqual(actions(), [true]);
  await ui.message({type:"music-dance-state", active:true, source:"player", ttl_ms:12000});
  assert.equal(stage.music.playing(), true);
  const panel = ui.view("GlassPanel");
  panel.onUpdateSettings({...panel.settings, musicDance:false});
  ui.view();
  assert.deepEqual(actions(), [true, false]);
  assert.equal(stage.music.playing(), false);
});

const clap = Float32Array.from({ length: 512 }, (_, i) => 0.35 * Math.sin(i * i) * Math.exp(-i / 96));
const silent = new Float32Array(512);
const settle = () => new Promise(resolve => setImmediate(resolve));

test("screen sharing revokes a music cue and requires fresh player activity when it ends", async () => {
  const ui = desktop();
  await ui.message({ type: "set-model-and-conf", model_info: { name: "jikimao_orbit", url: "builtin:orbit" } });
  const stage = ui.view("Live2DStage");
  stage.onModelLoaded(true);
  ui.view();
  const player = { type: "music-dance-state", active: true, source: "player", ttl_ms: 4000 };
  await ui.message(player);
  assert.equal(stage.music.playing(), true);
  ui.action("toggle-watch");
  ui.view();
  assert.equal(stage.music.playing(), false);
  await settle();
  assert.equal(ui.view("FloatingPill").watching, true);
  await ui.message(player);
  await ui.message({ ...player, source: "watch" });
  assert.equal(stage.music.playing(), false);
  ui.action("stop-watch");
  await settle();
  assert.equal(ui.view("FloatingPill").watching, false);
  assert.equal(stage.music.playing(), false);
  await ui.message(player);
  assert.equal(stage.music.playing(), true);
  assert.deepEqual(ui.sent.filter(m => m.type === "music-dance-toggle").map(m => m.enabled), [true, false, true]);
});

async function openDesktop(storage, { enrolled = false, ...options } = {}) {
  const ui = desktop({ storage, sound: true, ...options });
  await ui.message(config);
  await ui.message({ type: "jikimao-mic-status", decision: enrolled ? "ready" : "off" });
  await ui.message(start);
  await ui.tick(600);
  await settle();
  // The server can signal readiness well before the model and setup appear.
  assert.equal(ui.starts, 0);
  ui.view("Live2DStage").onModelLoaded(true);
  ui.view();
  ui.view();
  ui.micMessages = () => ui.sent.filter(message => message.type.startsWith("mic-"));
  return ui;
}

function beginPhrase(device) {
  device.onSpeechStart();
  device.onSpeechRealStart();
}

test("a new installation waits for the entire welcome flow even with an existing voiceprint", async () => {
  for (const autoStartMic of [false, true]) {
    const ui = await openDesktop(new Map(), { enrolled: true, autoStartMic });
    const setup = ui.view("WelcomeSetup");
    assert.ok(setup && !setup.voiceOnly);
    // VoiceSetup also reports success when the local registration already exists.
    setup.voice.props.onDone(true);
    ui.view();
    await ui.message(start);
    await ui.tick(600);
    await settle();
    assert.equal(ui.starts, 0);
    ui.view("WelcomeSetup").onFinish(true, false);
    ui.view();
    await ui.tick(600);
    await settle();
    assert.equal(ui.view("WelcomeSetup"), undefined);
    assert.equal(ui.starts, Number(autoStartMic));
    assert.equal(ui.view("FloatingPill").micOn, autoStartMic);
  }
});

test("optional voiceprints never block normal speech or restart, including older text-only profiles", async () => {
  for (const autoStartMic of [false, true]) {
    const storage = new Map();
    const first = await openDesktop(storage, { autoStartMic });
    first.view("WelcomeSetup").voice.props.onDone(false);
    const setup = first.view("WelcomeSetup");
    assert.ok(setup && !setup.voice);
    assert.equal(first.starts, 0);
    setup.onFinish(false, false);
    first.view();
    await settle();
    assert.equal(first.starts, Number(autoStartMic));
    if (!autoStartMic) first.view("FloatingPill").onToggleMic();
    await settle();
    assert.equal(first.view("WelcomeSetup"), undefined);
    assert.equal(first.view("FloatingPill").micOn, true);
    beginPhrase(first.device);
    first.device.onSpeechEnd(new Float32Array([0.1]));
    const [data, end] = first.micMessages();
    assert.equal(data.type, "mic-audio-data");
    assert.equal(end.type, "mic-audio-end");
    assert.equal(end.ownerOnly, false);
    assert.equal(end.voiceEnrollment, undefined);

    storage.set("jikimao.voicePending.v1", "yes");
    const ui = desktop({ storage, sound: true, autoStartMic: false });
    await ui.message(config);
    await ui.message(start);
    ui.action("toggle-mic");
    await settle();
    assert.equal(ui.view("WelcomeSetup"), undefined);
    assert.equal(ui.starts, 1);
    assert.ok(ui.voice.hold());
    ui.voice.saved();
    ui.voice.release();
    beginPhrase(ui.device);
    ui.device.onSpeechEnd(new Float32Array([0.2]));
    assert.equal(ui.sent.at(-1).ownerOnly, true);
  }
});

test("registering later from Settings keeps drafts mounted and returns to a muted mic", async () => {
  for (const save of [true, false]) {
    const ui = await openDesktop(new Map(), { autoStartMic: false });
    ui.view("WelcomeSetup").voice.props.onDone(false);
    ui.view("WelcomeSetup").onFinish(true, false);
    ui.view();
    ui.action("open-panel");
    ui.view("GlassPanel").onVoiceSetup();
    const dialog = ui.view("WelcomeSetup");
    assert.equal(dialog.voiceOnly, true);
    assert.ok(ui.view("GlassPanel").open);
    assert.equal(ui.starts, 0);
    const voice = dialog.voice.props;
    assert.equal(await voice.startMic(), "");
    assert.ok(ui.voice.hold());
    voice.stopMic();
    ui.voice.release();
    voice.onDone(save);
    await settle();
    assert.equal(ui.view("WelcomeSetup"), undefined);
    assert.equal(ui.view("FloatingPill").micOn, false);
    assert.ok(ui.view("GlassPanel").open);
    assert.equal(ui.starts, 1);
    ui.action("toggle-mic");
    await settle();
    beginPhrase(ui.device);
    ui.device.onSpeechEnd(new Float32Array([0.1]));
    assert.equal(ui.sent.at(-1).ownerOnly, save);
  }
});

test("voice setup refuses a remote API or socket before starting capture", async () => {
  for (const endpoint of [{ backendHttpUrl: "https://example.invalid" },
                          { backendWsUrl: "wss://example.invalid/client-ws" }]) {
    const ui = await openDesktop(new Map(), endpoint);
    const step = ui.view("WelcomeSetup").voice.props;
    assert.ok(await step.startMic());
    assert.equal(ui.starts, 0);
    assert.deepEqual(ui.micMessages(), []);
  }
});

test("setup audio before hold, before arming and after device shutdown never becomes a chat turn", async () => {
  const ui = await openDesktop(new Map());
  const step = ui.view("WelcomeSetup").voice.props;
  assert.equal(await step.startMic(), "");
  const device = ui.device;
  const samples = new Float32Array([0.25]);
  beginPhrase(device);
  device.onSpeechEnd(samples);
  assert.deepEqual(ui.micMessages(), []);
  assert.ok(ui.voice.hold());
  beginPhrase(device);
  ui.voice.arm("test-enrollment");
  device.onSpeechEnd(samples);
  assert.deepEqual(ui.micMessages(), []);
  beginPhrase(device);
  device.onSpeechEnd(samples);
  assert.deepEqual(ui.micMessages(), [
    { type: "mic-audio-data", audio: [0.25] },
    { type: "mic-audio-end", voiceEnrollment: "test-enrollment" },
  ]);

  beginPhrase(device);
  ui.voice.arm();
  ui.voice.saved();
  step.stopMic();
  ui.voice.release();
  step.onDone(true);
  const rest = ui.view("WelcomeSetup");
  assert.ok(rest && !rest.voice);
  await ui.message(start);
  await ui.tick(600);
  await settle();
  assert.equal(ui.starts, 1);
  assert.equal(ui.view("FloatingPill").micOn, false);
  rest.onFinish(true, false);
  ui.view();
  await ui.tick(600);
  await settle();
  assert.equal(ui.view("FloatingPill").micOn, true);
  assert.notEqual(ui.device, device);
  device.onSpeechEnd(samples);
  assert.equal(ui.micMessages().length, 2);
});

async function listening(options = {}) {
  const ui = desktop({ sound: true, ...options });
  await ui.message(config);
  ui.view("Live2DStage").onModelLoaded(true);
  await ui.message({ type: "jikimao-mic-status", decision: "ready" });
  await ui.message(start);
  await ui.tick(600);
  await settle();
  assert.equal(ui.view("FloatingPill").micOn, true);
  ui.sent.length = 0;
  ui.reply = id => ui.message({ type: "mic-sound-response", id });
  ui.update = patch => {
    const panel = ui.view("GlassPanel");
    panel.onUpdateSettings({ ...panel.settings, ...patch });
    ui.view();
  };
  ui.feed = (singing = false, device = ui.device) => {
    for (let i = 0; i < (singing ? 60 : 30); i++) {
      ui.now += 32;
      const hz = [196, 220, 262, 247][Math.floor(i / 16)];
      const frame = singing
        ? Float32Array.from({ length: 512 }, (_, j) => 0.08 * Math.sin(2 * Math.PI * hz * j / 16000))
        : [2, 14, 26].includes(i) ? clap : silent;
      device.onFrameProcessed({ isSpeech: singing ? 0.96 : 0.02 }, frame);
      if (singing && i === 0) device.onSpeechStart();
      if (singing && i === 8) device.onSpeechRealStart();
    }
  };
  return ui;
}

test("keyboard taps and sustained notes cannot prompt an acoustic reply, even from an old backend", async () => {
  for (const portable of [true, false]) {
    const ui = await listening({ portable });
    // Settings imported from older installations must not enable the retired path.
    ui.update({ soundReactions: true });
    for (const singing of [false, false, true]) {
      ui.feed(singing);
      await ui.reply(1);
      assert.equal(ui.view("ComicBubble").visible, false);
      assert.deepEqual(ui.sent, []);
    }
  }
});

test("legacy sound packets cannot open a bubble while watching or after playback", async () => {
  const ui = await listening();
  ui.action("toggle-watch");
  await settle();
  assert.equal(ui.view("FloatingPill").watching, true);
  ui.sent.length = 0;
  ui.feed();
  await ui.reply(1);
  assert.deepEqual(ui.sent, []);
  assert.equal(ui.view("ComicBubble").visible, false);
  ui.action("stop-watch");
  await settle();
  assert.equal(ui.view("FloatingPill").watching, false);
  ui.sent.length = 0;
  ui.playing = true;
  ui.feed();
  ui.playing = false;
  ui.now += 8000;
  ui.feed();
  await ui.reply(2);
  assert.deepEqual(ui.sent, []);
  assert.equal(ui.view("ComicBubble").visible, false);
});

test("a normal speech segment still follows the existing owner-only audio route", async () => {
  const ui = await listening();
  ui.feed();
  ui.device.onSpeechStart();
  ui.device.onSpeechRealStart();
  ui.device.onSpeechEnd(new Float32Array(16000).fill(.125));
  await settle();
  assert.ok(ui.sent.some(m => m.type === "mic-audio-data"));
  assert.equal(ui.sent.at(-1).type, "mic-audio-end");
  assert.equal(ui.sent.at(-1).ownerOnly, true);
  assert.equal(ui.sent.at(-1).voiceMargin, 0.05);
  assert.equal(ui.sent.some(m => m.type === "mic-sound-cue"), false);
});

test("muting during enrollment discards its unfinished phrase and detaches the old device", async () => {
  const ui = await listening();
  const old = ui.device;
  assert.ok(ui.voice.hold());
  ui.voice.arm("synthetic-enrollment");
  ui.feed(true);
  ui.voice.release();
  assert.equal(ui.voice.canProbe(), false);
  // MicVAD.destroy does not fire onSpeechEnd. The application must discard
  // the interrupted sample before a new device starts delivering frames.
  ui.action("toggle-mic");
  ui.view();
  ui.action("toggle-mic");
  await settle();
  assert.equal(ui.view("FloatingPill").micOn, true);
  assert.equal(ui.voice.canProbe(), true);
  ui.now += 2000;
  old.onSpeechEnd(new Float32Array([0.1]));
  ui.feed(false, old);
  assert.deepEqual(ui.sent, []);
  ui.feed();
  assert.deepEqual(ui.sent, []);
});
