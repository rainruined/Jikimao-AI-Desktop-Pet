"use strict";
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = file => fs.readFileSync(path.join(__dirname, "../electron", file), "utf8");
const page = "file:///fixture/dist/index.html";

// Exercise the original main process, preload and menu handlers against a fake
// profile. No Electron process, network access or native dialogs are needed.
function desktop({ prefs = {}, installer = "ja", system = "ko-KR" } = {}) {
  const ui = {};
  const stored = { ...prefs };
  const handlers = {};
  const renderer = new EventEmitter();
  const app = Object.assign(new EventEmitter(), {
    setName(name) { ui.title = name; }, getPath: () => "/fixture/profile",
    getPreferredSystemLanguages: () => [system],
    setAppUserModelId() {}, setPath() {}, setAppLogsPath() {},
    requestSingleInstanceLock: () => true, whenReady: () => ({ then: run => run() }),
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
      });
    }
    isDestroyed() { return false; }
    isFocused() { return false; }
    setIgnoreMouseEvents() {}
    setTitle(title) { this.title = title; }
    loadFile() {}
  }
  class Tray {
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
      existsSync(file) { return file.endsWith("ui-prefs.json"); },
      mkdirSync() {},
      readFileSync(file) { assert.equal(path.basename(file), "ui-prefs.json"); return JSON.stringify(stored); },
      writeFileSync(file, contents) { assert.equal(path.basename(file), "ui-prefs.json"); Object.assign(stored, JSON.parse(contents)); },
    },
    "node:crypto": { randomBytes: () => Buffer.alloc(32) },
    "./desktop-session.cjs": { installSession() {} },
    "./agy-pet.cjs": { page },
    "./ui-language.cjs": language.exports,
    "./pet-window.cjs": require("../electron/pet-window.cjs"),
    "./outfit-menu.cjs": require("../electron/outfit-menu.cjs"),
    "../portable.cjs": { services: [], uiLanguage: installer, port: 22222 },
    net: {}, child_process: {},
  };
  const context = { __dirname, ui, setInterval: () => 1, require: name => modules[name],
    process: { argv: [], env: { JIKIMAO_DEV_PREVIEW: "1", JIKIMAO_PORTABLE: "1" },
               execPath: "/fixture/client/app.exe", platform: "win32" } };
  vm.runInNewContext(source("main.cjs") + "\nglobalThis.ui.boot = emitBootStatus", context);
  ui.reload = () => vm.runInNewContext(source("preload.cjs"), { ...context });
  ui.reload();
  const otherWindow = { isDestroyed: () => false, webContents: {
    getURL: () => page, send: (channel, value) => { if (channel === "jkm-ui-language") listeners.push(value); },
  } };
  windows.push(otherWindow);
  return { ui, listeners, stored, handlers, event };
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
