"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { EventEmitter } = require("node:events");

function desktop() {
  const handlers = {};
  const calls = [];
  const page = "file:///fixture/index.html";
  const actions = [];
  const sender = { mainFrame: { url: page }, send: (...args) => actions.push(args) };
  const menu = [];
  const Menu = { buildFromTemplate(items) { menu.push(...items); return { popup() {} }; } };
  const win = { webContents: sender, isDestroyed: () => false, isFocused: () => true };
  const visited = [];
  const app = Object.assign(new EventEmitter(), {
    requestSingleInstanceLock: () => true, setName() {}, setAppUserModelId() {},
    setPath() {}, getPath: () => "/fixture", setAppLogsPath() {}, whenReady: () => ({ then() {} }),
  });
  const dialog = { async showOpenDialog(parent, opts) {
    assert.equal(parent, win);
    calls.push(opts);
    return { canceled: calls.length > 1, filePaths: ["D:/demo/live.model3.json"] };
  } };
  const ipcMain = { handle(key, fn) { handlers[key] = fn; }, on(key, fn) { handlers[key] = fn; } };
  const modules = {
    electron: { app, ipcMain, dialog, Menu, shell: {async openExternal(address) { visited.push(address); }} },
    fs: { existsSync: () => false, mkdirSync() {} },
    net: {}, child_process: {}, path, "./agy-pet.cjs": { page },
    "./console-window.cjs": require("../electron/console-window.cjs"),
    "./outfit-menu.cjs": require("../electron/outfit-menu.cjs"),
    "./ui-language.cjs": require("../electron/ui-language.cjs"),
    "./pet-window.cjs": require("../electron/pet-window.cjs"),
    "./desktop-session.cjs": { readDesktopSecret: () => "demo" },
  };
  const source = fs.readFileSync(path.join(__dirname, "../electron/main.cjs"), "utf8");
  vm.runInNewContext(source + "\nmainWindow = win; setupIPC();", {
    win, __dirname, require: (key) => modules[key],
    process: { platform: "win32", env: { JIKIMAO_DEV_PREVIEW: "1" }, execPath: "/fixture/app.exe" },
  });
  return { handlers, sender, calls, menu, actions, win, visited };
}

test("only a focused local settings panel can visit a known provider key page", async () => {
  const { handlers, sender, visited, win } = desktop();
  const open = handlers["jkm-open-key-page"];
  const event = { sender, senderFrame: sender.mainFrame };
  assert.equal(await open(event, "gemini"), false);
  handlers["jkm-set-overlay"](event, true, "panel", true);
  assert.equal(await open({sender, senderFrame:{...sender.mainFrame}}, "gemini"), false);
  for (const value of ["https://example.invalid", "custom", "gemini/other", "__proto__", ["grok"], {}])
    assert.equal(await open(event, value), false);
  assert.deepEqual(visited, []);
  for (const value of ["gemini","grok","deepseek"]) assert.equal(await open(event, value), true);
  win.isFocused = () => false;
  assert.equal(await open(event, "grok"), false);
  assert.deepEqual(visited, ["https://aistudio.google.com/apikey",
    "https://console.x.ai/team/default/api-keys", "https://platform.deepseek.com/api_keys"]);
});

test("pet context menu has one console entry and no separate studio entry", () => {
  const { handlers, menu, actions } = desktop();
  handlers["jkm-pet-context-menu"]({}, {});
  const items = menu.filter(item => /角色工坊|控制台/.test(item.label));
  assert.equal(items.length, 1);
  assert.equal(items[0].label, "打开控制台");
  items[0].click();
  assert.deepEqual(actions, [["jkm-pet-action", "open-panel"]]);
});

test("studio opens a native Live2D picker only for the local desktop frame", async () => {
  const { handlers, sender, calls } = desktop();
  const picker = handlers["jkm-select-live2d"];
  const event = { sender, senderFrame: sender.mainFrame };
  assert.equal(await picker({ sender, senderFrame: { url: sender.mainFrame.url } }, false), null);
  assert.equal(await picker(event, "D:/demo"), null);
  assert.equal(calls.length, 0);
  assert.equal(await picker(event, false), "D:/demo/live.model3.json");
  assert.equal(calls[0].filters[0].extensions.join(","), "json,zip");
  assert.equal(await picker(event, true), null);
  assert.equal(calls[1].properties.join(","), "openDirectory");
});
