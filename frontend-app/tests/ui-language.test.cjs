"use strict";
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const { PassThrough } = require("node:stream");
const test = require("node:test");
const vm = require("node:vm");

const source = file => fs.readFileSync(path.join(__dirname, "../electron", file), "utf8");
const page = "file:///fixture/dist/index.html";

// Exercise the original main process, preload and menu handlers against a fake
// profile. No Electron process, network access or native dialogs are needed.
function desktop({ prefs = {}, installer = "ja", system = "ko-KR", platform = "win32", guard } = {}) {
  const ui = {};
  const stored = { ...prefs };
  const handlers = {};
  const renderer = new EventEmitter();
  const app = Object.assign(new EventEmitter(), {
    setName(name) { ui.title = name; }, getPath: () => "/fixture/profile",
    getPreferredSystemLanguages: () => [system],
    setAppUserModelId() {}, setPath() {}, setAppLogsPath() {},
    getVersion: () => "1.2.3",
    requestSingleInstanceLock(data) { ui.lock = data; return true; },
    whenReady: () => ({ then: run => run() }),
  });
  const language = {};
  vm.runInNewContext(source("ui-language.cjs"), { module: language });
  const listeners = [];
  const windows = [];
  class BrowserWindow extends EventEmitter {
    static getAllWindows() { return windows; }
    constructor(options) {
      super();
      ui.window = this;
      windows.push(this);
      this.title = options.title;
      this.webContents = Object.assign(new EventEmitter(), {
        mainFrame: { url: page }, getURL: () => page,
        send: (channel, value) => renderer.emit(channel, null, value),
        setWindowOpenHandler: decide => { ui.openWindow = decide; },
      });
    }
    isDestroyed() { return false; }
    isFocused() { return false; }
    setAlwaysOnTop() {}
    setIgnoreMouseEvents(ignore) { this.ignoring = ignore; }
    getNativeWindowHandle() { return Buffer.from([42, 0, 0, 0]); }
    setTitle(title) { this.title = title; }
    loadFile() {}
  }
  class Tray extends EventEmitter {
    constructor() { super(); ui.trayIcon = this; }
    setToolTip(label) { ui.tooltip = label; }
    setContextMenu(menu) { ui.tray = menu.items; }
  }
  const ipcMain = { on(key, fn) { handlers[key] = fn; }, handle(key, fn) { handlers[key] = fn; } };
  const event = () => ({ sender: ui.window.webContents, senderFrame: ui.window.webContents.mainFrame });
  renderer.send = (name, ...args) => handlers[name](event(), ...args);
  renderer.invoke = async (name, ...args) => handlers[name](event(), ...args);
  renderer.sendSync = name => {
    const ev = event();
    handlers[name](ev);
    return ev.returnValue;
  };
  const electron = {
    app, BrowserWindow, Tray, ipcMain, ipcRenderer: renderer,
    contextBridge: { exposeInMainWorld(key, value) { ui[key] = value; } },
    Menu: { buildFromTemplate(items) { return { items, popup() { ui.context = items; } }; } },
    dialog: { async showOpenDialog(_, options) { ui.picker = options; return { canceled: true }; } },
    nativeImage: { createEmpty() {} },
    screen: { on() {}, getPrimaryDisplay: () => ({ workArea: { x: 0, y: 0, width: 1280, height: 720 } }) },
  };
  const modules = {
    electron, path, fs: {
      existsSync(file) { return file.endsWith("ui-prefs.json") || (!!guard && file === "/fixture/guard.py"); },
      mkdirSync() {},
      readFileSync(file) { assert.equal(path.basename(file), "ui-prefs.json"); return JSON.stringify(stored); },
      writeFileSync(file, contents) { assert.equal(path.basename(file), "ui-prefs.json"); Object.assign(stored, JSON.parse(contents)); },
    },
    "node:crypto": { randomBytes: () => Buffer.alloc(32) },
    "./desktop-session.cjs": { installSession() {} },
    "./agy-pet.cjs": { page },
    "./ui-language.cjs": language.exports,
    "./pet-window.cjs": require("../electron/pet-window.cjs"),
    "./console-window.cjs": require("../electron/console-window.cjs"),
    "./outfit-menu.cjs": require("../electron/outfit-menu.cjs"),
    "../portable.cjs": { services: [], uiLanguage: installer, port: 22222, topGuard: { script: "/fixture/guard.py" } },
    net: {}, child_process: { spawn: () => guard },
  };
  const context = { __dirname, ui, setInterval: () => 1, require: name => modules[name],
    process: { argv: [], env: { JIKIMAO_DEV_PREVIEW: "1", JIKIMAO_PORTABLE: "1" },
               execPath: "/fixture/client/app.exe", platform } };
  vm.runInNewContext(source("main.cjs") + "\nglobalThis.ui.boot = emitBootStatus", context);
  ui.reload = () => vm.runInNewContext(source("preload.cjs"), { ...context });
  ui.reload();
  const otherWindow = { isDestroyed: () => false, webContents: {
    getURL: () => page, send: (channel, value) => { if (channel === "jkm-ui-language") listeners.push(value); },
  } };
  windows.push(otherWindow);
  return { app, ui, listeners, stored, handlers, event };
}

test("desktop startup prefers the saved interface language, then installer, then system", () => {
  assert.equal(desktop({ prefs: { uiLanguage: "zh" } }).ui.petApi.uiLanguage, "zh");
  assert.equal(desktop({ prefs: { uiLanguage: "toString" } }).ui.petApi.uiLanguage, "ja");
  assert.equal(desktop({ installer: null }).ui.petApi.uiLanguage, "ko");
  assert.equal(desktop({ installer: "bad", system: "zh_Hant_TW" }).ui.petApi.uiLanguage, "zh");
  assert.equal(desktop({ installer: null, system: "fr-FR" }).ui.petApi.uiLanguage, "en");
});

test("a broken installation can still show a localized error before Electron is ready", () => {
  const entry = fs.readFileSync(path.join(__dirname, "../../tools/windows/portable.cjs"), "utf8");
  function earlyError(saved, marker, missingCatalog = false) {
    const language = { exports: {} };
    vm.runInNewContext(source("ui-language.cjs"), { module: language });
    let message, code;
    const modules = {
      "node:path": path,
      "node:fs": {
        statSync(file) {
          if (path.basename(file) !== "ui-language.txt") throw new Error("missing runtime");
          return { size: marker.length };
        },
        readFileSync(file) {
          return path.basename(file) === "ui-language.txt" ? marker : JSON.stringify({ uiLanguage: saved });
        },
      },
      "./electron/ui-language.cjs": missingCatalog ? undefined : language.exports,
      electron: {
        app: { exit: value => { code = value; }, getLocale: () => "ko-KR" },
        dialog: { showErrorBox: (title, text) => { message = text; } },
      },
    };
    vm.runInNewContext(entry, { process: { execPath: "/fixture/client/app.exe" }, require: name => modules[name] });
    assert.equal(code, 1);
    return message;
  }
  assert.match(earlyError("zh", "ja"), /无法读取程序/);
  assert.match(earlyError(null, "ja"), /アプリ/);
  assert.match(earlyError("bad", "en"), /writable/);
  assert.match(earlyError(undefined, "bad"), /설치/);
  assert.match(earlyError(null, "ja", true), /reinstall/);
});

test("preload and tray switch live across windows, reload and restart without changing other settings", async () => {
  const { ui, listeners, stored } = desktop({ prefs: { showFloatingPill: false } });
  const changes = [];
  const off = ui.petApi.onUiLanguage(value => changes.push(value));
  const statuses = [];
  ui.petApi.onBootStatus(status => statuses.push(status));
  ui.boot({ phase: "error", progress: 0, items: [{ id: "backend", ready: false, error: "serviceError" }] });
  assert.match(statuses.at(-1).error, /Guide.ja.txt/);
  assert.equal(ui.window.title, "とてもねこ");
  ui.petApi.setUiLanguage("en");
  assert.equal(ui.tooltip, "Gemini-chan");
  assert.ok(ui.tray.some(item => item.label === "Open control panel"));
  assert.match(statuses.at(-1).error, /Guide.en.txt/);
  const languages = ui.tray.find(item => item.label === "Language").submenu;
  assert.equal(languages.find(item => item.checked).label, "English");
  languages.find(item => item.label === "한국어").click();
  assert.match(statuses.at(-1).error, /Guide.ko.txt/);
  ui.petApi.showPetContextMenu({ micOn: false });
  assert.ok(ui.context.some(item => item.label === "마이크 켜기"));
  await ui.petApi.selectLive2D(false);
  assert.equal(ui.picker.buttonLabel, "가져오기");
  off();
  ui.petApi.setUiLanguage("zh");
  assert.equal(ui.window.title, "极其猫");
  assert.equal(ui.tooltip, "极其猫");
  assert.deepEqual(changes, ["en", "ko"]);
  assert.deepEqual(listeners, ["en", "ko", "zh"]);
  assert.deepEqual(stored, { showFloatingPill: false, uiLanguage: "zh" });
  ui.reload();
  assert.equal(ui.petApi.uiLanguage, "zh");
  assert.equal(desktop({ prefs: stored }).ui.petApi.uiLanguage, "zh");
});

test("invalid locale, stale renderer, child frame and generic preferences cannot override language", () => {
  const { ui, handlers, event, stored, listeners } = desktop();
  for (const bad of [null, {}, "de", "ko-KR", "__proto__", true]) ui.petApi.setUiLanguage(bad);
  handlers["jkm-set-ui-language"]({ ...event(), sender: {} }, "zh");
  handlers["jkm-set-ui-language"]({ ...event(), senderFrame: {} }, "zh");
  ui.petApi.saveUiPrefs({ uiLanguage: "zh", showFloatingPill: false });
  assert.deepEqual(stored, { showFloatingPill: false });
  assert.deepEqual(listeners, []);
  assert.equal(ui.title, "とてもねこ");
});

function desktopEntry(options) {
  const { app, ui, handlers, event, stored } = desktop(options);
  const actions = [];
  ui.petApi.onPetAction(action => actions.push(action));
  const win = Object.assign(ui.window, {
    visible: true, minimized: false, focused: false, focusable: false, focusCount: 0, raised: 0,
    getBounds: () => ({x: 0, y: 0, width: 640, height: 500}),
    getContentBounds() { return this.getBounds(); },
    setBounds() {}, setSkipTaskbar() {},
    setFocusable(enabled) { this.focusable = enabled; },
    isFocused() { return this.focused; },
    focus() { assert.ok(this.focusable); this.focused = true; this.focusCount++; },
    blur() { this.focused = false; },
    isVisible() { return this.visible; },
    showInactive() { this.visible = true; },
    isMinimized() { return this.minimized; },
    restore() { this.minimized = false; },
    moveTop() { this.raised++; },
  });
  win.webContents.isDestroyed = () => false;
  const again = (data = ui.lock) => app.emit("second-instance", {}, ["--toggle-mic"], "/other", data);
  const click = () => ui.trayIcon.emit("click");
  return { win, ui, app, handlers, event, stored, actions, again, click, overlay: ui.petApi.setOverlayOpen };
}

const mouseOptions = menu => menu.find(item => item.label === "Mouse interaction").submenu;
const activeMouseOption = menu => mouseOptions(menu).find(item => item.checked).label;

test("a fresh desktop accepts clicks and drags until the guard reports a full-screen app", () => {
  const guard = Object.assign(new EventEmitter(), { stdout: new PassThrough() });
  const { win, ui, overlay, handlers, event, stored } = desktopEntry({ installer: "en", guard });
  const hover = ui.petApi.updateComponentHover;
  const report = line => guard.stdout.write(line);
  assert.equal(activeMouseOption(ui.tray), "Click through in full screen only");
  assert.equal(win.ignoring, true); // empty desktop
  hover("live2d-model", true);
  assert.equal(win.ignoring, false); // even before the guard starts
  win.webContents.emit("did-finish-load");
  hover("live2d-drag", true);
  hover("live2d-model", false);
  report("FULLSC");
  report("REEN 1\n");
  assert.equal(win.ignoring, false); // finish the drag already in progress
  hover("live2d-drag", false);
  hover("floating-pill", true);
  report("INTERACT 1\n");
  assert.equal(win.ignoring, true);
  report("INTERACT 0\nFULLSCREEN 0\n");
  assert.equal(win.ignoring, false); // floating controls also work without a modifier
  handlers["jkm-pet-away"](event(), true);
  assert.equal(win.ignoring, true);
  handlers["jkm-pet-away"](event(), false);
  assert.equal(win.ignoring, false);
  assert.equal(win.focusCount, 0);
  report("FULLSCREEN 1\n");
  overlay(true, "input", true);
  assert.equal(win.ignoring, false);
  overlay(false, "pet", true);
  hover("live2d-model", true);
  assert.equal(win.ignoring, true);
  guard.emit("exit");
  assert.equal(win.ignoring, false);
  assert.equal(stored.inputPolicy, undefined);
});

test("both native menus preserve explicit mouse choices across reloads and restarts", () => {
  for (const [inputPolicy, label] of [
    ["obsolete", "Click through in full screen only"],
    ["fullscreen", "Click through in full screen only"],
    ["modifier", "Click through unless Ctrl + Alt is held"],
    ["through", "Always click through"],
    ["direct", "Click the character to interact"],
  ]) {
    const { ui, stored } = desktop({ installer: "en", prefs: { inputPolicy } });
    assert.equal(activeMouseOption(ui.tray), label);
    ui.petApi.showPetContextMenu({});
    assert.equal(activeMouseOption(ui.context), label);
    const next = inputPolicy === "through" ? "direct" : "through";
    const title = next === "through" ? "Always click through" : "Click the character to interact";
    mouseOptions(ui.context).find(item => item.label === title).click();
    assert.equal(activeMouseOption(ui.tray), title);
    ui.petApi.saveUiPrefs({ inputPolicy, showFloatingPill: false });
    ui.reload();
    ui.petApi.showPetContextMenu({});
    assert.equal(activeMouseOption(ui.context), title);
    assert.deepEqual(stored, { inputPolicy: next, showFloatingPill: false });
    const restarted = desktop({ installer: "en", prefs: stored });
    assert.equal(activeMouseOption(restarted.ui.tray), title);
    mouseOptions(restarted.ui.tray).find(item => item.label === label).click();
    assert.equal(restarted.stored.inputPolicy, inputPolicy === "obsolete" ? "fullscreen" : inputPolicy);
  }
});

test("relaunches during startup never bypass setup or reopen a closed wizard", () => {
  const { ui, win, actions, again, click, overlay, handlers, event } = desktopEntry();
  again();
  click();
  overlay(false, "error", false);
  handlers["jkm-set-overlay"]({ ...event(), senderFrame: {} }, false, "pet", true);
  assert.deepEqual(actions, []);
  assert.equal(win.focusCount, 0);
  overlay(true, "panel", true);
  assert.equal(win.focusCount, 1);
  assert.equal(win.ignoring, false);
  overlay(false, "error", true);
  assert.equal(win.focusable, false);
  assert.equal(win.ignoring, true);
  assert.deepEqual(actions, []);
  ui.trayIcon.emit("right-click");
  assert.deepEqual(actions, []);
  click();
  assert.deepEqual(actions, ["open-panel"]);
  assert.equal(win.focusable, false); // wait for the renderer to actually open
});

test("a pending Windows activation opens the console once when ready, including after reload", () => {
  const { win, actions, again, click, overlay } = desktopEntry();
  again();
  again();
  click();
  overlay(false, "error", true);
  assert.deepEqual(actions, ["open-panel"]);
  win.webContents.emit("did-start-navigation", {}, page, false, true);
  again();
  assert.deepEqual(actions, ["open-panel"]);
  overlay(false, "error", true);
  overlay(false, "error", true);
  assert.deepEqual(actions, ["open-panel", "open-panel"]);
});

test("desktop and tray activation preserve the current input, wizard, editor or image", () => {
  const { win, actions, again, click, overlay } = desktopEntry();
  for (const mode of ["input", "panel", "studio", "image"]) {
    overlay(true, mode, true);
    assert.ok(win.focused);
    win.blur();
    win.minimized = true;
    win.visible = false;
    again();
    assert.ok(win.visible && !win.minimized && win.focused);
    win.blur();
    click();
    assert.ok(win.focused);
    const focused = win.focusCount;
    click();
    assert.equal(win.focusCount, focused);
  }
  assert.deepEqual(actions, []);
  overlay(true, "error", false);
  click();
  assert.equal(win.raised, 1);
  assert.equal(win.focused, false);
  assert.deepEqual(actions, []);
});

test("activation is scoped to this Windows edition and version and stops on quit", () => {
  const { app, ui, actions, again, click, overlay } = desktopEntry();
  assert.deepEqual({ ...ui.lock }, { client: "portable", version: "1.2.3" });
  overlay(false, "error", true);
  again({ ...ui.lock, version: "1.2.4" });
  again({ ...ui.lock, client: "preview" });
  again(null);
  assert.deepEqual(actions, []);
  again();
  app.emit("before-quit");
  click();
  again();
  assert.deepEqual(actions, ["open-panel"]);
  const linux = desktopEntry({ platform: "linux" });
  linux.overlay(false, "error", true);
  linux.click();
  linux.again();
  assert.deepEqual(linux.actions, []);
});
