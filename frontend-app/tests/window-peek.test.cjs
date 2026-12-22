"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const { EventEmitter } = require("node:events");

test("manual peek switch needs the local window and exact HWND without prompts", async () => {
  const app = Object.assign(new EventEmitter(), {
    requestSingleInstanceLock: () => true, setName() {}, setAppUserModelId() {},
    whenReady: () => ({ then() {} }),
  });
  const handlers = {};
  let prompts = 0, calls = 0;
  const ipcMain = { handle(key, fn) { handlers[key] = fn; }, on() {} };
  const dialog = { async showMessageBox() { prompts++; return { response: 1 }; } };
  const desktopCapturer = { async getSources(options) {
    calls++;
    assert.equal(options.types.join(), "window");
    assert.equal(options.thumbnailSize.width + options.thumbnailSize.height, 0);
    return [{ id: "screen:123:0" }, { id: "window:12:0" }, { id: "window:123:0" }];
  } };
  const page = "file:///fixture/index.html";
  const wc = { mainFrame: { url: page } };
  const win = { webContents: wc, isDestroyed: () => false };
  const ev = { sender: wc, senderFrame: wc.mainFrame };
  const modules = {
    "./console-window.cjs": require("../electron/console-window.cjs"),
    "./outfit-menu.cjs": require("../electron/outfit-menu.cjs"),
    "./ui-language.cjs": require("../electron/ui-language.cjs"),
    "./pet-window.cjs": require("../electron/pet-window.cjs"),
    electron: { app, desktopCapturer, ipcMain, dialog }, fs: { existsSync: () => false },
    net: {}, child_process: {}, path, "./agy-pet.cjs": { page },
  };
  const source = fs.readFileSync(path.join(__dirname, "../electron/main.cjs"), "utf8");
  vm.runInNewContext(source + "\nmainWindow = win; setupIPC();", {
    win, __dirname, require: (key) => modules[key],
    process: { platform: "win32", env: {}, execPath: "/fixture/app.exe" },
  });
  const setPeek = handlers["jkm-set-window-peek"];
  const sourceId = handlers["jkm-window-peek-source"];
  assert.equal(handlers["jkm-peek-screen"], undefined);
  assert.equal(await sourceId(ev, "123"), null);
  assert.equal(await setPeek({ sender: {}, senderFrame: wc.mainFrame }, true), false);
  assert.equal(calls, 0);
  assert.equal(await setPeek(ev, true), true);
  assert.equal(await setPeek(ev, true), true);
  assert.equal(prompts, 0);
  assert.equal(await sourceId(ev, "screen:123:0"), null);
  assert.equal(await sourceId(ev, "123"), "window:123:0");
  assert.equal(await sourceId(ev, "1"), null);
  assert.equal(await setPeek(ev, false), true);
  assert.equal(await sourceId(ev, "123"), null);
  assert.equal(calls, 2);
});
