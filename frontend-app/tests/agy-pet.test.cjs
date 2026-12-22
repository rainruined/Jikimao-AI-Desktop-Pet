"use strict";
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { test } = require("node:test");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const vm = require("node:vm");
const { setupAgy, modelHandler, page } = require("../electron/agy-pet.cjs");

test("only trusted main frame sends manual text; cancellation, stream and shutdown", async () => {
  const win = new EventEmitter();
  const sent = [];
  const wc = win.webContents = Object.assign(new EventEmitter(), {
    mainFrame: { url: page }, isDestroyed: () => false, getURL: () => page,
    send: (...args) => sent.push(args), setWindowOpenHandler(fn) { this.open = fn; },
    session: { setPermissionRequestHandler() {}, setPermissionCheckHandler() {} },
  });
  const handlers = {};
  const event = { sender: wc, senderFrame: wc.mainFrame };
  let started = 0, closed = 0, cancelled = 0;
  class Session {
    constructor(opts) {
      started++;
      assert.deepEqual(fs.readdirSync(opts.cwd), []);
      this.opts = opts;
    }
    async send(text) {
      this.opts.onStatus("等待回复");
      this.opts.onText(text);
    }
    cancel() { cancelled++; }
    close() { closed++; }
  }
  const controller = setupAgy({
    ipcMain: { handle(key, fn) { handlers[key] = fn; } },
    protocol: { handle() {} }, win, Session,
  });
  assert.equal(started, 0);
  assert.equal(wc.open().action, "deny");
  let denied = false;
  wc.emit("will-navigate", { preventDefault() { denied = true; } });
  assert.ok(denied);
  const send = handlers["agy:send"];
  assert.throws(() => send({ ...event, sender: {} }, "test"));
  assert.throws(() => send({ ...event, senderFrame: { url: page } }, "test"));
  assert.equal((await send(event, "")).ok, false);
  assert.equal(started, 0);
  assert.match(handlers["agy:model"](event), /^jkm-model:\/\/local\/.+\.model3\.json$/);
  assert.deepEqual(await send(event, "你好"), { ok: true });
  assert.deepEqual(sent, [["agy:status", "等待回复"], ["agy:text", "你好"]]);
  handlers["agy:cancel"](event);
  await send(event, "再见");
  win.emit("closed");
  controller.close();
  assert.deepEqual([started, cancelled, closed], [1, 1, 1]);
});

test("model protocol serves only local Live2D assets and blocks external paths", async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "jkm-model-test-"));
  const model = path.join(root, "cat.model3.json");
  t.after(() => { fs.unlinkSync(model); fs.rmdirSync(root); });
  fs.writeFileSync(model, "{}");
  const handler = modelHandler(model);
  const read = (url) => handler({ url, method: "GET" });
  const response = await read("jkm-model://local/cat.model3.json");
  assert.equal(await response.text(), "{}");
  assert.equal(response.headers.get("Access-Control-Allow-Origin"), "*");
  for (const url of ["jkm-model://other/cat.model3.json", "jkm-model://local/..%2Ffile.png",
    "jkm-model://local/%2F%2Fhost/share.png", "jkm-model://local/a%5Cb.png", "jkm-model://local/any.json", "jkm-model://local/C%3A/foo.png"]) {
    assert.equal((await read(url)).status, 403);
  }
});

test("only AGY preload receives CLI bindings", () => {
  const source = fs.readFileSync(path.join(__dirname, "../electron/preload.cjs"), "utf8");
  for (const active of [false, true]) {
    let api;
    vm.runInNewContext(source, {
      process: { argv: active ? ["--jikimao-brain=agy"] : [] },
      require: () => ({
        contextBridge: { exposeInMainWorld(_, value) { api = value; } },
        ipcRenderer: { sendSync: () => "en", invoke: (...args) => args },
      }),
    });
    assert.equal(api.brainMode, active ? "agy" : "api");
    if (active) assert.deepEqual(api.agySend("喵"), ["agy:send", "喵"]);
    else assert.equal(api.agySend, undefined);
  }
});

test("AGY pet starts and quits without launcher, network, or service subprocesses", async () => {
  const source = fs.readFileSync(path.join(__dirname, "../electron/main.cjs"), "utf8");
  for (const env of [{ JIKIMAO_BRAIN: "agy" }, { JIKIMAO_AGY_ONLY: "1" }]) {
    let configured = 0, closed = 0;
    const app = Object.assign(new EventEmitter(), {
      setName() {}, setAppUserModelId() {}, getPath: () => os.tmpdir(), setPath() {},
      requestSingleInstanceLock: () => true, whenReady: () => Promise.resolve(),
    });
    class BrowserWindow extends EventEmitter {
      constructor(options) {
        super();
        assert.equal(options.webPreferences.sandbox, true);
        assert.equal(options.focusable, false);
        assert.ok(options.width < 1280 && options.height < 720);
        assert.ok(options.webPreferences.additionalArguments.includes("--jikimao-compact"));
        this.webContents = new EventEmitter();
      }
      setAlwaysOnTop() {}
      isDestroyed() { return false; }
      isFocused() { return false; }
      setIgnoreMouseEvents() {}
      loadURL(url) { assert.equal(url, page); }
    }
    const forbid = () => assert.fail("unexpected service, network, or config access");
    const modules = {
      "./console-window.cjs": require("../electron/console-window.cjs"),
      "./outfit-menu.cjs": require("../electron/outfit-menu.cjs"),
      "./ui-language.cjs": require("../electron/ui-language.cjs"),
      "./pet-window.cjs": require("../electron/pet-window.cjs"),
      path,
      net: { Socket: forbid },
      fs: { existsSync: () => false, mkdirSync() {}, readFileSync: forbid },
      child_process: { spawn: forbid, spawnSync: forbid },
      "./agy-pet.cjs": {
        page,
        setupAgy() { configured++; return { close() { closed++; } }; },
      },
      electron: {
        app, BrowserWindow,
        Tray: class { setToolTip() {} setContextMenu() {} },
        protocol: { registerSchemesAsPrivileged() {} },
        ipcMain: { handle() {}, on() {} },
        nativeImage: { createEmpty() {} },
        Menu: { buildFromTemplate() {} },
        screen: Object.assign(new EventEmitter(), {
          getPrimaryDisplay: () => ({workArea: {x:0, y:0, width:1280, height:720}}),
        }),
      },
    };
    vm.runInNewContext(source, {
      require: (name) => modules[name], __dirname, setInterval: () => 1, clearInterval() {},
      process: { env: { ...env, VITE_DEV_SERVER_URL: "https://invalid.local" }, platform: "win32" },
    });
    await new Promise((done) => setImmediate(done));
    assert.equal(configured, 1);
    app.emit("before-quit");
    assert.equal(closed, 1);
  }
});
