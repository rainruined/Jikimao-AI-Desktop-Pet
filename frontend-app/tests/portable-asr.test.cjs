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
  return (imports = {}, window) => {
    const exports = {};
    const navigator = { mediaDevices: { async getUserMedia() {
      return { getTracks: () => [{ stop() {} }] };
    } } };
    vm.runInNewContext(code, { exports, window, performance, URL, Math, navigator, require: key => imports[key] });
    return exports;
  };
}
const music = service("musicDance")();
const wardrobeApi = service("api")(), outfits = service("outfits")();
const grokPhone = service("grokPhone")();
const voice = service("voiceInput");
const microphone = service("vadMic");
const companion = service("companion"), consoleView = service("consoleView")();
const chatLog = service("chatLog"), feedback = service("toolFeedback")(), expressions = service("expressionText")({ "./studio": { emotionLabels: {} } });

function desktop({ portable = true, previewMode = false, autoStartMic = true, sound = false, delayWardrobe = false,
                   storage = new Map([["jikimao.welcome.v1", "done"]]), ownWindow = false,
                   backendHttpUrl = "http://127.0.0.1:20000",
                   backendWsUrl = "ws://127.0.0.1:20000/client-ws" } = {}) {
  const lib = {}, slots = [], effects = [], timers = new Map(), sent = [];
  const ui = { shown: 0, starts: 0, sent, now: 0, wardrobe: [], outfits: [], switches: [], storage };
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
      ...wardrobeApi,
      fetchModels: (base, role) => delayWardrobe
        ? new Promise((resolve, reject) => ui.wardrobe.push({ role, resolve, reject }))
        : Promise.resolve({ models: [] }),
      switchLive2DModel: (base, name, persist, role) => new Promise((resolve, reject) => {
        ui.finishSwitch = resolve;
        ui.outfits.push({ name, role, resolve, reject });
      }),
    },
    "./services/musicDance": music,
    "./services/outfits": outfits,
    "./components/useCompanion": {
      useCompanion: () => ({ summary: {state: "pending", roles: []} }),
      useTheme: role => ({ choice: "auto", palette: companion().automaticTheme(role) }),
      useColorMode: preference => preference,
    },
    "./services/consoleView": consoleView,
    "./services/avatars": { figureFor: () => ({}), rememberFigure: async () => {} },
    "./components/host": { Host: "Host", useEscape() {} },
    "./services/studio": {
      studioRequest: (base, path, body) => new Promise((resolve, reject) => { ui.switches.push({ path, body, resolve, reject }); }),
      changeRoster: (base, action, role_id, active_role_id) => new Promise((resolve, reject) => {
        ui.switches.push({ path: "/" + action, body: { role_id, active_role_id }, resolve, reject });
      }),
    },
    "./services/welcomeSetup": { awaitSetup: request => request },
    "./services/grokPhone": grokPhone,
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
      localVoiceEndpoint: url => /^https?:\/\/127\.0\.0\.1:|^wss?:\/\/127\.0\.0\.1:/.test(url),
      SpeechInterrupt: class { stopTurn() {} invalidate() {} beginTurn() {} acceptsAudio() { return true; } },
      voiceInput: { bind(check) { ui.canEnroll = check; return () => {}; }, endUtterance: () => undefined },
    },
    "./services/vadMic": { VadMicController: Vad },
    // Play a line the moment it arrives. The test decides when the queue is empty.
    "./services/audioPlayer": { AudioQueuePlayer: class {
      constructor(callbacks) { ui.audio = callbacks; }
      setVolume() {} stopAll() {} isBusy() { return !!ui.playing; }
      enqueue(payload) { this.enqueued = payload; ui.audio.onPlayStart(payload); }
    } },
    "./services/toolFeedback": feedback,
    "./services/starCat": { spokenFace: value => value, supportsStarBeat: () => true },
    "./services/expressionText": expressions,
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
      localPort: portable ? 20000 : undefined, previewMode, updateComponentHover() {},
      setOverlayOpen(open, mode) { ui.overlay = open ? mode : ""; },
      onPetAction(cb) { ui.action = cb; return () => {}; },
      showPetContextMenu(menu) { ui.outfitMenu = menu.outfits; },
      ...(ownWindow ? {
        consoleWindow: { show: () => { ui.shown++; }, minimize() {}, close() {}, onFront(cb) { ui.front = cb; return () => {}; } },
        setPetAway(away) { ui.away = away; },
      } : {}),
    },
    setInterval() {}, clearInterval() {},
    setTimeout(fn, delay) { timers.set(++seq, { fn, delay }); return seq; },
    clearTimeout(id) { timers.delete(id); },
  };
  imports["./services/companion"] = companion({}, window);
  imports["./services/chatLog"] = chatLog({}, window);
  ui.talk = id => JSON.parse(JSON.stringify(imports["./services/chatLog"].chatLog.entries(id)));
  vm.runInNewContext(outputText, {
    exports: lib, window, document: events, matchMedia: () => ({ ...events, matches: false }), navigator: { platform: "Win32" }, WebSocket: Socket,
    performance: { now: () => ui.now },
    require: key => imports[key] ?? new Proxy({}, { get: (_, name) => name }),
  });
  const flatten = node => Array.isArray(node) ? node.flatMap(flatten)
    // The console's own window asks for its pages once it is there.
    : typeof node === "function" ? flatten(node(true))
    : node?.props ? [node, ...flatten(node.props.children)] : [];
  ui.view = name => {
    index = 0;
    const tree = lib.App();
    for (const run of effects.splice(0)) run();
    return flatten(tree).find(node => (node.type?.name || node.type) === name)?.props;
  };
  ui.tick = async delay => {
    for (const [id, timer] of [...timers]) if (timer.delay === delay && timers.delete(id)) timer.fn();
    await Promise.resolve();
  };
  ui.message = data => ui.socket.onmessage({ data: JSON.stringify(data) });
  // The colours and brightness on the outermost element cover every surface.
  ui.root = () => { index = 0; return lib.App().props; };
  ui.view();
  ui.socket.onopen();
  return ui;
}

const unavailable = { type: "jikimao-mic-status", decision: "unavailable", reason: "runtime" };
const start = { type: "control", text: "start-mic" };
const config = { type: "set-model-and-conf", model_info: { name: "cat" } };

test("Grok transcription status is scoped to the current socket role and never posts to chat", async () => {
  const ui = desktop();
  const status = () => ui.view("GlassPanel").micStatus;
  const signal = { type: "grok-voice-status", role_id: "grokchan", status: "ok" };
  await ui.message(signal);
  assert.doesNotMatch(status(), /Grok/);
  await ui.message({ ...config, conf_uid: "grokchan" });
  await ui.message(start);
  await ui.message({ type: "jikimao-mic-status", decision: "owner" });
  const previous = ui.view("ComicBubble").notice;
  const sent = ui.sent.length;
  for (const [code, expected] of [
    ["ok", /本次由 Grok Voice 3\.0 识别/],
    ["fallback", /未完成识别.*本机识别/],
    ["auth", /授权失败.*本机识别/],
    ["timeout", /响应超时.*本机识别/],
    ["unavailable", /暂时不可用.*本机识别/],
  ]) {
    await ui.message({ ...signal, status: code, reason: "private-fixture" });
    assert.match(status(), /已识别为本人/);
    assert.match(status(), expected);
    assert.doesNotMatch(status(), /private-fixture/);
    assert.equal(ui.view("ComicBubble").notice, previous);
    assert.equal(ui.sent.length, sent);
  }
  const original = status();
  await ui.message({ ...signal, role_id: "other" });
  await ui.message({ ...signal, status: "constructor" });
  await ui.message({ ...signal, status: ["ok"] });
  assert.equal(status(), original);
  await ui.message({ ...config, conf_uid: "other" });
  await ui.message(signal);
  assert.doesNotMatch(status(), /Grok/);
});

test("Grok status retains voiceprint scores and clears for playback, ASR failure and disconnect", async () => {
  const ui = desktop();
  const status = () => ui.view("GlassPanel").micStatus;
  const signal = { type: "grok-voice-status", role_id: "grokchan", status: "ok" };
  await ui.message({ ...config, conf_uid: "grokchan" });
  await ui.message(start);
  await ui.message({ type: "jikimao-mic-status", decision: "owner", score: 0.91, threshold: 0.71 });
  await ui.message(signal);
  assert.match(status(), /相似度.*阈值.*Grok Voice/);
  await ui.message({ type: "jikimao-mic-status", decision: "playback" });
  await ui.message(signal);
  assert.equal(status(), "桌面外放，已忽略");
  await ui.message({ type: "jikimao-mic-status", decision: "owner" });
  await ui.message(signal);
  assert.match(status(), /已识别为本人.*Grok Voice/);
  await ui.message(unavailable);
  await ui.message(signal);
  assert.match(status(), /运行库/);
  assert.doesNotMatch(status(), /Grok/);
  ui.socket.close();
  await ui.message(signal);
  assert.equal(status(), "");
});

test("the settings panel can distinguish characters with identical display names", async () => {
  const ui = desktop();
  for (const conf_uid of ["cat", "bat"]) {
    await ui.message({ ...config, conf_name: "Twin", conf_uid });
    const panel = ui.view("GlassPanel");
    assert.equal(panel.currentConfName, "Twin");
    assert.equal(panel.currentConfUid, conf_uid);
  }
});

const studioOf = ui => ui.view("GlassPanel").studio.props.children.props.children.props;

test("API setup from the studio opens the desktop character's own settings without another connection", async () => {
  const ui = desktop();
  await ui.message({ ...config, conf_uid: "cat" });
  const socket = ui.socket;
  ui.action("open-studio");
  assert.equal(ui.view("GlassPanel").view.page, "studio");
  studioOf(ui).onConfigureConnection();
  const panel = ui.view("GlassPanel");
  assert.ok(panel.open);
  assert.deepEqual({ ...panel.view }, { page: "settings", section: "model", chat: false });
  assert.equal(panel.studio, false);
  assert.equal(panel.currentConfUid, "cat");
  assert.equal(ui.socket, socket);
  assert.equal(ui.sent.some(message => message.type === "switch-config"), false);
  assert.equal(ui.switches.length, 0);
});

test("a new character arrives with the studio open for API setup, later edits close normally", async () => {
  const ui = desktop();
  const panel = () => ui.view("GlassPanel");
  await ui.message({ ...config, conf_uid: "cat" });
  ui.action("open-studio");
  const initial = ui.socket;
  studioOf(ui).onApply(undefined, { id: "bat", name: "Bat" });
  assert.equal(panel().arriving.id, "bat");
  assert.equal(studioOf(ui).justActivated, "bat");
  assert.notEqual(ui.socket, initial);
  ui.socket.onopen();
  await ui.message({ ...config, conf_uid: "bat" });
  assert.equal(panel().currentConfUid, "bat");
  assert.equal(panel().view.page, "studio");
  studioOf(ui).onConfigureConnection();
  assert.equal(panel().view.section, "model");
  ui.action("open-studio");
  panel();
  assert.equal(studioOf(ui).justActivated, undefined);
  studioOf(ui).onApply();
  assert.equal(panel().open, false);
});

test("choosing a character colours the whole console at once and keeps the page through the reconnect", async () => {
  const ui = desktop();
  const panel = () => ui.view("GlassPanel");
  await ui.message({ ...config, conf_name: "Cat", conf_uid: "jikimao_001" });
  ui.view("Live2DStage").onModelLoaded(true);
  ui.action("open-panel");
  panel().onView({ page: "settings", section: "tools", chat: false });
  assert.equal(ui.root()["data-theme"], "iris");
  const socket = ui.socket;
  const pending = panel().onSwitchRole({ id: "grokchan", name: "Grok" });
  // Nothing is committed yet, but there is already one answer to "whose console is this?".
  assert.equal(panel().arriving.id, "grokchan");
  assert.equal(ui.root()["data-theme"], "garnet");
  assert.equal(panel().currentConfUid, "jikimao_001");
  assert.equal(ui.socket, socket);
  assert.deepEqual({ ...ui.switches[0].body }, { role_id: "grokchan", active_role_id: "jikimao_001" });
  await ui.tick(240);
  assert.equal(panel().arriving.id, "grokchan");
  ui.switches[0].resolve({ active: "grokchan" });
  assert.equal(await pending, "");
  panel();
  assert.notEqual(ui.socket, socket);
  ui.socket.onopen();
  assert.equal(ui.root()["data-theme"], "garnet");
  await ui.message({ ...config, conf_name: "Grok", conf_uid: "grokchan" });
  ui.view("Live2DStage").onModelLoaded(true);
  panel();
  await ui.tick(240);
  assert.equal(panel().arriving, undefined);
  assert.equal(panel().currentConfUid, "grokchan");
  assert.equal(ui.root()["data-theme"], "garnet");
  assert.deepEqual({ ...panel().view }, { page: "settings", section: "tools", chat: false });
  assert.ok(panel().open);
});

test("a refused switch hands everything back to the character who never left", async () => {
  const ui = desktop();
  const panel = () => ui.view("GlassPanel");
  await ui.message({ ...config, conf_name: "Cat", conf_uid: "jikimao_001" });
  ui.action("open-panel");
  const socket = ui.socket;
  const pending = panel().onSwitchRole({ id: "grokchan", name: "Grok" });
  assert.equal(ui.root()["data-theme"], "garnet");
  ui.switches[0].reject(new Error("角色或立绘不可用，请在角色工坊检查。"));
  assert.match(await pending, /角色工坊/);
  assert.equal(panel().arriving, undefined);
  assert.equal(ui.root()["data-theme"], "iris");
  assert.equal(ui.socket, socket);
  panel().onRepairRole("grokchan");
  assert.equal(studioOf(ui).initialRole, "grokchan");
  assert.equal(panel().currentConfUid, "jikimao_001");
});

test("the studio's subject owns the colours only while the studio is open and nobody is arriving", async () => {
  const ui = desktop();
  const panel = () => ui.view("GlassPanel");
  await ui.message({ ...config, conf_name: "Cat", conf_uid: "jikimao_001" });
  ui.action("open-panel");
  panel().onCreateRole();
  assert.equal(studioOf(ui).create, true);
  studioOf(ui).onSubject({ id: "", name: "Sora", kind: "draft", palette: "azure" });
  assert.equal(ui.root()["data-theme"], "azure");
  assert.equal(panel().subject.name, "Sora");
  void panel().onSwitchRole({ id: "grokchan", name: "Grok" });
  assert.equal(ui.root()["data-theme"], "garnet");
  assert.equal(panel().subject, undefined);
  ui.switches[0].reject(new Error());
  await new Promise(setImmediate);
  assert.equal(ui.root()["data-theme"], "azure");
  // Choosing the desktop character herself only puts the draft away.
  const key = panel().studio.props.children.props.children;
  assert.equal(await panel().onSwitchRole({ id: "jikimao_001", name: "Cat" }), "");
  assert.equal(ui.switches.length, 1);
  assert.equal(studioOf(ui).create, undefined);
  studioOf(ui).onSubject(undefined);
  assert.equal(ui.root()["data-theme"], "iris");
  assert.ok(key);
});

test("launch and reconnect keep the last character's name and colours instead of a stranger's", async () => {
  const storage = new Map([["jikimao.welcome.v1", "done"], ["jikimao.lastRole.v1", JSON.stringify({ id: "grokchan", name: "Grok" })]]);
  const ui = desktop({ storage });
  assert.equal(ui.root()["data-theme"], "garnet");
  assert.deepEqual({ ...ui.view("GlassPanel").shown }, { id: "grokchan", name: "Grok" });
  await ui.message({ ...config, conf_name: "Cat", conf_uid: "jikimao_001" });
  ui.view();
  ui.socket.close();
  assert.equal(ui.view("GlassPanel").currentConfUid, "");
  assert.equal(ui.view("GlassPanel").shown.name, "Cat");
  assert.equal(ui.root()["data-theme"], "iris");
  assert.equal(JSON.parse(storage.get("jikimao.lastRole.v1")).id, "jikimao_001");
  storage.set("jikimao.lastRole.v1", "{broken");
  assert.equal(desktop({ storage }).view("GlassPanel").shown.id, "");
});

const words = entries => entries.map(e => [e.role, e.state, e.lines.join("|")]);
const line = (text, extra = {}) => ({ type: "audio", display_text: { text }, ...extra });

test("a console in its own window never turns the pet's window into a panel", async () => {
  const ui = desktop({ ownWindow: true });
  await ui.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  ui.view("Live2DStage").onModelLoaded(true);
  ui.action("open-panel");
  assert.equal(ui.view("GlassPanel").open, true);
  assert.deepEqual([ui.overlay, ui.view("ConsoleWindow").open, ui.root()["data-away"]], ["", true, undefined]);
  // There is one of her. In front, the page that shows her has her. Behind
  // another program, minimised or on a page without her, she is on the desktop.
  const at = (front, page) => {
    ui.front(front);
    if (page) ui.view("GlassPanel").onView({ page, section: "model", chat: false });
    ui.view(); ui.view();
    return [ui.away, ui.root()["data-away"], ui.view("GlassPanel").petHidden];
  };
  assert.deepEqual(at(true), [true, true, true]);
  assert.deepEqual(at(false), [false, undefined, false]);
  for (const [page, away] of [["settings", false], ["skins", false], ["studio", true], ["memory", false], ["home", true]])
    assert.deepEqual(at(true, page), [away, away || undefined, away], page);
  // Asking again brings the same window back instead of closing it.
  const shown = ui.shown;
  ui.view("FloatingPill").onOpenPanel();
  assert.deepEqual([ui.view("GlassPanel").open, ui.shown], [true, shown + 1]);
  // The desktop text box may stand next to it, but not under a pet nobody sees.
  at(false);
  ui.action("toggle-input");
  assert.deepEqual([ui.view("GlassPanel").open, ui.view("BottomInputBar").open, ui.overlay], [true, true, "input"]);
  at(true);
  assert.deepEqual([ui.view("BottomInputBar").open, ui.view("GlassPanel").open], [false, true]);
  ui.view("GlassPanel").onZoomImage("http://127.0.0.1:20000/one.png");
  ui.view();
  assert.equal(ui.overlay, "", "a picture opened in the console belongs in its window");
  ui.view("LastEscape").run();
  assert.equal(ui.view("GlassPanel").open, true);
  ui.view("LastEscape").run();
  assert.equal(ui.view("GlassPanel").open, false);
  ui.view();
  assert.deepEqual([ui.away, ui.overlay], [false, ""]);
});

test("the taskbar closes the console through the page, and a lost window falls back to the pet's", async () => {
  const ui = desktop({ ownWindow: true });
  await ui.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  ui.view("Live2DStage").onModelLoaded(true);
  ui.action("open-panel");
  const asked = [], panel = ui.view("GlassPanel");
  panel.guardRef.current = next => asked.push(next);
  ui.action("close-panel");
  const shown = ui.shown;
  await ui.tick(60);
  assert.deepEqual([asked.length, ui.view("GlassPanel").open, ui.shown], [1, true, shown + 1], "a question must be visible");
  asked[0]();
  assert.equal(ui.view("GlassPanel").open, false);
  panel.guardRef.current = null;
  ui.action("open-panel");
  ui.action("panel-gone");
  assert.equal(ui.view("GlassPanel").open, false);
  ui.action("open-panel");
  ui.view("ConsoleWindow").onFail();
  assert.equal(ui.view("ConsoleWindow"), undefined);
  ui.view();
  assert.deepEqual([ui.view("GlassPanel").open, ui.overlay], [true, "panel"]);

  // The setup guide has no unsaved page behind it, so it closes like with Escape.
  const first = desktop({ ownWindow: true, storage: new Map() });
  await first.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  first.view("Live2DStage").onModelLoaded(true);
  first.view(); first.view();
  const { closeRequest } = first.view("WelcomeSetup");
  first.action("close-panel");
  assert.equal(first.view("WelcomeSetup").closeRequest, closeRequest + 1);
  assert.equal(first.overlay, "");
});

test("deleting the current character hands the desktop over first, others leave it alone", async () => {
  const ui = desktop();
  const connect = async (id, name) => {
    await ui.message({ ...config, conf_uid: id, conf_name: name });
    ui.view("Live2DStage").onModelLoaded(true);
  };
  await connect("rain", "小雨");
  ui.action("open-panel");
  const roster = { active: "rain", owner: "cat", keep_days: 30, deleted: [] };
  let result = ui.view("GlassPanel").onDeleteRole({ id: "snow", name: "小雪" }, { id: "cat", name: "Cat" });
  assert.deepEqual({ ...ui.switches[0].body }, { role_id: "snow", active_role_id: "rain" });
  assert.equal(ui.view("GlassPanel").arriving, undefined);
  ui.switches[0].resolve(roster);
  assert.equal(await result, roster);
  assert.equal(ui.view("GlassPanel").connected, true);

  result = ui.view("GlassPanel").onDeleteRole({ id: "rain", name: "小雨" }, { id: "cat", name: "Cat" });
  assert.deepEqual({ ...ui.view("GlassPanel").arriving }, { id: "cat", name: "Cat" });
  ui.switches[1].reject(new Error("没能删除角色，请稍后再试。"));
  await assert.rejects(result, /没能删除/);
  assert.deepEqual([ui.view("GlassPanel").arriving, ui.view("GlassPanel").currentConfUid], [undefined, "rain"]);

  result = ui.view("GlassPanel").onDeleteRole({ id: "rain", name: "小雨" }, { id: "cat", name: "Cat" });
  ui.switches[2].resolve({ ...roster, active: "cat" });
  await result;
  assert.equal(ui.view("GlassPanel").currentConfUid, "");
  ui.view(); ui.socket.onopen();
  await connect("cat", "Cat");
  ui.view(); ui.view();
  await ui.tick(240);
  assert.deepEqual([ui.view("GlassPanel").arriving, ui.view("GlassPanel").currentConfUid, ui.view("GlassPanel").open], [undefined, "cat", true]);
});

test("the console and the desktop bar write into one conversation, with one draft", async () => {
  const ui = desktop();
  await ui.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  ui.view("Live2DStage").onModelLoaded(true);
  ui.action("open-panel");
  const panel = ui.view("GlassPanel");
  assert.equal(await panel.onSend("在控制台打的"), true);
  assert.deepEqual(ui.sent.at(-1), { type: "text-input", text: "在控制台打的", images: [], staleWatch: false });
  await ui.message({ type: "control", text: "conversation-chain-start" });
  assert.deepEqual(words(ui.talk("cat")), [["human", "done", "在控制台打的"], ["ai", "waiting", ""]]);
  await ui.message(line("收到。"));
  await ui.message({ type: "backend-synth-complete" });
  assert.deepEqual(words(ui.talk("cat")).at(-1), ["ai", "done", "收到。"]);
  assert.equal(panel.drafts, ui.view("BottomInputBar").drafts);
  assert.equal(panel.draftKey, ui.view("BottomInputBar").draftKey);
  // Out to the desktop, and back again into the open conversation.
  panel.onOpenChat();
  assert.deepEqual([ui.view("GlassPanel").open, ui.view("BottomInputBar").open], [false, true]);
  assert.equal(await ui.view("BottomInputBar").onSendText("在桌面打的", true), true);
  assert.deepEqual(words(ui.talk("cat")).at(-1), ["human", "done", "在桌面打的"]);
  ui.view("BottomInputBar").onExpand();
  assert.deepEqual([ui.view("GlassPanel").open, ui.view("BottomInputBar").open], [true, false]);
  assert.deepEqual({ ...ui.view("GlassPanel").view }, { page: "home", section: "model", chat: true });
  ui.socket.readyState = 3;
  assert.equal(await ui.view("GlassPanel").onSend("没连上"), false);
  assert.equal(ui.talk("cat").some(e => e.lines[0] === "没连上"), false);
});

test("voice, interruptions, tools and failures reach the conversation, touches do not", async () => {
  const ui = desktop();
  const turn = source => ui.message({ type: "control", text: "conversation-chain-start", source });
  await ui.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  ui.view("Live2DStage").onModelLoaded(true);
  await turn();
  await ui.message({ type: "user-input-transcription", text: "帮我查一下" });
  await ui.message({ type: "tool_call_status", tool_name: "web_search", status: "running" });
  assert.deepEqual(words(ui.talk("cat")), [["human", "done", "帮我查一下"], ["ai", "waiting", ""]]);
  assert.deepEqual([ui.talk("cat")[0].voice, ui.talk("cat")[1].notice.status], ["owner", "running"]);
  await ui.message(line("查到了。"));
  await ui.message({ type: "interrupt-signal" });
  assert.deepEqual(words(ui.talk("cat")).at(-1), ["ai", "stopped", "查到了。"]);
  await turn();
  await ui.message({ type: "error", message: "Traceback: private-fixture" });
  assert.deepEqual(words(ui.talk("cat")).at(-1), ["ai", "failed", ""]);
  assert.doesNotMatch(JSON.stringify(ui.talk("cat")), /private-fixture/);
  const before = ui.talk("cat").length;
  await turn("tap");
  await ui.message(line("嘿嘿。"));
  await ui.message({ type: "backend-synth-complete" });
  assert.equal(ui.talk("cat").length, before);
  assert.equal(ui.view("GlassPanel").speech, "嘿嘿。");
});

test("the live copy on the home page speaks with the same face, voice and pauses as the pet", async () => {
  const ui = desktop(), acts = [];
  await ui.message({ ...config, conf_uid: "cat", conf_name: "Cat" });
  ui.view("Live2DStage").onModelLoaded(true);
  ui.view("GlassPanel").performer.current = {
    ponder: on => acts.push(["ponder", on]), quiet: () => acts.push(["quiet"]), lip: v => acts.push(["lip", v]),
    speak: (face, text, voiced) => acts.push(["speak", text, voiced]),
  };
  await ui.message({ type: "control", text: "conversation-chain-start" });
  ui.view();
  await ui.message(line("你好", { audio: "AAAA" }));
  ui.audio.onVolume(.4);
  ui.audio.onQueueEmpty();
  ui.view();
  assert.deepEqual(acts, [["ponder", true], ["speak", "你好", true], ["lip", .4], ["quiet"], ["ponder", false]]);
});

const wardrobeRows = [{ name: "jikimao", url: "/chibi.model3.json" }, { name: "StarCat_Reactions", url: "/regular.model3.json" }];
const afterWardrobe = () => new Promise(resolve => setImmediate(resolve));
async function openWardrobe(ui, uid = "cat") {
  await ui.message({ ...config, conf_uid: uid, model_info: wardrobeRows[0] });
  return ui.view("Live2DStage");
}

test("the first context menu shares the initial list and repeated clicks start just one switch", async () => {
  const ui = desktop({ delayWardrobe: true });
  const stage = await openWardrobe(ui);
  const opening = stage.onContextMenu();
  assert.equal(ui.wardrobe.length, 1);
  ui.wardrobe[0].resolve({ models: wardrobeRows });
  await opening;
  const choices = () => Array.from(ui.outfitMenu[0].items, item => [item.name, item.checked]);
  assert.deepEqual(choices(), [["StarCat_Reactions", false], ["jikimao", true]]);
  ui.view();
  ui.action("outfit:unknown");
  ui.action("outfit:jikimao");
  ui.action("outfit:StarCat_Reactions");
  ui.action("outfit:StarCat_Reactions");
  assert.deepEqual(ui.outfits.map(x => [x.role, x.name]), [["cat", "StarCat_Reactions"]]);
  ui.outfits[0].resolve({ ok: true, model_info: wardrobeRows[1], expressions: [] });
  await afterWardrobe();
  const next = ui.view("Live2DStage");
  assert.equal(next.modelInfo.name, "StarCat_Reactions");
  await next.onContextMenu();
  assert.deepEqual(choices(), [["StarCat_Reactions", true], ["jikimao", false]]);
});

test("a failed first read retries on right-click without blocking the rest of the menu", async () => {
  const ui = desktop({ delayWardrobe: true });
  const stage = await openWardrobe(ui);
  ui.wardrobe[0].reject(new Error("failed to read"));
  await afterWardrobe();
  const opening = stage.onContextMenu();
  assert.equal(ui.wardrobe.length, 2);
  await ui.tick(500);
  await opening;
  assert.equal(ui.outfitMenu.length, 0);
  ui.wardrobe[1].resolve({ models: wardrobeRows });
  await afterWardrobe();
  await ui.view("Live2DStage").onContextMenu();
  assert.equal(ui.outfitMenu[0].items.length, 2);
});

test("a native menu from the old character cannot select a shared outfit on a new one", async () => {
  const ui = desktop({ delayWardrobe: true });
  const first = await openWardrobe(ui, "a");
  ui.wardrobe[0].resolve({ models: wardrobeRows });
  await first.onContextMenu();
  await openWardrobe(ui, "b");
  ui.wardrobe[1].resolve({ models: wardrobeRows });
  await afterWardrobe();
  const next = ui.view("Live2DStage");
  ui.action("outfit:StarCat_Reactions");
  assert.equal(ui.outfits.length, 0);
  await next.onContextMenu();
  ui.action("outfit:StarCat_Reactions");
  assert.deepEqual(ui.outfits.map(x => x.role), ["b"]);
});

test("outfit failures keep the old rig, refresh stale memberships and never display arbitrary error text", async () => {
  const ui = desktop({ delayWardrobe: true });
  const stage = await openWardrobe(ui);
  ui.wardrobe[0].resolve({ models: wardrobeRows });
  await stage.onContextMenu();
  for (const [error, message, refresh] of [
    [new Error("private diagnostic"), /换装失败/, false],
    [new wardrobeApi.OutfitSwitchError(400), /模型或贴图/, false],
    [new wardrobeApi.OutfitSwitchError(500), /安装目录是否可写/, false],
    [new wardrobeApi.OutfitSwitchError(404), /重新打开衣橱/, true],
    [new wardrobeApi.RoleChanged(), /角色已切换/, true],
  ]) {
    const before = ui.wardrobe.length;
    ui.view();
    ui.action("outfit:StarCat_Reactions");
    ui.outfits.at(-1).reject(error);
    await afterWardrobe();
    assert.equal(ui.view("Live2DStage").modelInfo.name, "jikimao");
    const notice = ui.view("ComicBubble").notice;
    assert.equal(notice.status, "error");
    assert.match(notice.text, message);
    assert.doesNotMatch(notice.text, /private diagnostic/);
    assert.equal(ui.wardrobe.length, before + Number(refresh));
    if (refresh) {
      assert.equal(ui.wardrobe.at(-1).role, "cat");
      ui.wardrobe.at(-1).resolve({ models: wardrobeRows });
      await afterWardrobe();
    }
  }
  ui.view();
  ui.action("outfit:StarCat_Reactions");
  ui.outfits.at(-1).resolve({ ok: true, model_info: wardrobeRows[1], expressions: [] });
  await afterWardrobe();
  assert.equal(ui.view("ComicBubble").notice, null);
});

test("a role change drops old wardrobe arrivals without unlocking or overwriting the next outfit", async () => {
  const ui = desktop({ delayWardrobe: true });
  const panel = () => ui.view("GlassPanel");
  const switchRole = async id => {
    await ui.message({ ...config, conf_name: "Twin", conf_uid: id, model_info: { name: id } });
    return panel();
  };
  const first = await switchRole("A");
  const old = first.onChangeOutfit("A2");
  const next = await switchRole("B");
  assert.equal(next.changingOutfit, false);
  assert.equal(next.models.length, 0);
  const fresh = next.onChangeOutfit("B2");
  assert.deepEqual(ui.wardrobe.map(item => item.role), ["A", "B"]);
  assert.deepEqual(ui.outfits.map(item => item.role), ["A", "B"]);
  ui.wardrobe[1].resolve({ models: [{ name: "B2" }] });
  ui.wardrobe[0].resolve({ models: [{ name: "A2" }] });
  ui.outfits[0].resolve({ model_info: { name: "A2" } });
  assert.equal(await old, false);
  assert.equal(panel().models[0].name, "B2");
  assert.equal(panel().activeModel.name, "B");
  assert.equal(panel().changingOutfit, true);
  ui.outfits[1].resolve({ model_info: { name: "B2" } });
  assert.equal(await fresh, true);
  assert.equal(panel().activeModel.name, "B2");
  assert.equal(panel().changingOutfit, false);
});

test("A to B to A invalidates old errors and list responses even with matching URL and role ID", async () => {
  const ui = desktop({ delayWardrobe: true });
  const panel = () => ui.view("GlassPanel");
  await ui.message({ ...config, conf_uid: "A" });
  const old = panel().onChangeOutfit("A2");
  await ui.message({ ...config, conf_uid: "B" });
  panel();
  await ui.message({ ...config, conf_uid: "A" });
  const latest = panel().onRefreshModels();
  ui.wardrobe[3].resolve({ models: [{ name: "new" }] });
  await latest;
  for (const request of ui.wardrobe.slice(0, 3)) request.resolve({ models: [{ name: "stale" }] });
  ui.outfits[0].reject(new Error("old error"));
  assert.equal(await old, false);
  assert.equal(panel().models[0].name, "new");
});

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

test("re-enrollment pauses active chat on installed and preview desktops until explicitly unmuted", async () => {
  for (const portable of [true, false]) {
    const ui = await listening({ portable, previewMode: !portable });
    const old = ui.device;
    beginPhrase(old);
    ui.action("open-panel");
    ui.view("GlassPanel").onVoiceSetup();
    const dialog = ui.view("WelcomeSetup");
    assert.equal(dialog.voiceOnly, true);
    assert.equal(ui.view("FloatingPill").micOn, false);
    old.onSpeechEnd(new Float32Array([0.1]));
    assert.equal(ui.starts, 1);
    assert.equal(ui.sent.filter(m => m.type.startsWith("mic-audio")).length, 0);
    assert.equal(await dialog.voice.props.startMic(), "");
    assert.ok(ui.voice.hold());
    ui.voice.release();
    dialog.voice.props.onDone(false);
    ui.view();
    await ui.message(start);
    await ui.tick(600);
    await settle();
    assert.equal(ui.starts, 2);
    assert.equal(ui.view("FloatingPill").micOn, false);
    assert.ok(ui.view("GlassPanel").open);
    ui.action("toggle-mic");
    await settle();
    beginPhrase(ui.device);
    ui.device.onSpeechEnd(new Float32Array([0.1]));
    assert.equal(ui.sent.at(-1).ownerOnly, true);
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
