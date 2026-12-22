"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { FRAME, consoleBounds, createConsole } = require("../electron/console-window.cjs");

const displays = [{ workArea: { x: 0, y: 0, width: 1920, height: 1040 } }, { workArea: { x: -1600, y: 100, width: 1600, height: 860 } }];
const beside = { x: 300, y: 140, width: 1152, height: 752 };

function fixture({ prefs = {}, quitting = false } = {}) {
  const sent = [], saved = [], calls = [];
  const pet = Object.assign(new EventEmitter(), { send: (...args) => sent.push(args), isDestroyed: () => false });
  const win = { webContents: pet, isDestroyed: () => false };
  const state = { quitting };
  const native = createConsole(win, { screen: { getAllDisplays: () => displays }, icon: "icon.ico", beside: () => beside,
    load: () => prefs, save: patch => saved.push(patch), closing: () => state.quitting });
  function open(frameName = FRAME) {
    const page = Object.assign(new EventEmitter(), { setWindowOpenHandler(fn) { child.opens = fn; } });
    const child = Object.assign(new EventEmitter(), {
      webContents: page, gone: false, focused: false, minimized: false, maximized: false,
      isDestroyed() { return this.gone; }, isFocused() { return this.focused; }, isMinimized() { return this.minimized; }, isMaximized() { return this.maximized; },
      getNormalBounds: () => ({ x: 40, y: 50, width: 900, height: 700 }), removeMenu: () => calls.push("no menu"),
      destroy() { this.gone = true; calls.push("destroy"); this.emit("closed"); },
    });
    for (const name of ["show", "focus", "minimize", "restore", "maximize", "setBackgroundColor"])
      child[name] = value => { calls.push(value === undefined ? name : [name, value]); if (name === "restore") child.minimized = false; };
    pet.emit("did-create-window", child, { frameName });
    return child;
  }
  return { native, pet, sent, saved, calls, state, open };
}

test("only the pet's page may open one empty, ordinary window", () => {
  const { native, open, calls } = fixture();
  const ask = (url, frameName) => native.decide({ url, frameName }).action;
  for (const [url, name] of [["about:blank", ""], ["about:blank", "other"], ["https://example.invalid", FRAME], ["file:///x.html", FRAME], ["", FRAME]])
    assert.equal(ask(url, name), "deny");
  const { action, overrideBrowserWindowOptions: options } = native.decide({ url: "about:blank", frameName: FRAME });
  assert.equal(action, "allow");
  const { alwaysOnTop, skipTaskbar, focusable, minimizable, resizable, show, transparent } = options;
  assert.deepEqual({ alwaysOnTop, skipTaskbar, focusable, minimizable, resizable, show, transparent },
    { alwaysOnTop: false, skipTaskbar: false, focusable: true, minimizable: true, resizable: true, show: false, transparent: false });
  assert.deepEqual({ x: options.x, y: options.y, width: options.width, height: options.height }, beside);
  assert.equal("preload" in options.webPreferences, false);
  const child = open();
  assert.equal(ask("about:blank", FRAME), "deny", "a second console");
  assert.equal(child.opens({ url: "about:blank", frameName: FRAME }).action, "deny");
  let blocked = false;
  child.webContents.emit("will-navigate", { preventDefault: () => { blocked = true; } }, "file:///dropped.png");
  assert.equal(blocked, true);
  assert.ok(calls.includes("no menu"), "Ctrl+R would empty the window");
  const other = open("popup");
  assert.equal(other.gone, true);
  assert.equal(native.window(), child);
});

test("the window comes back where it was, unless its title bar would be out of reach", () => {
  const place = saved => consoleBounds(displays, saved, beside);
  assert.deepEqual(place({ x: -1500, y: 140, width: 1000, height: 700 }), { x: -1500, y: 140, width: 1000, height: 700 });
  assert.deepEqual(place({ x: 1700, y: 900, width: 1000, height: 700 }), { x: 1700, y: 900, width: 1000, height: 700 });
  for (const lost of [undefined, null, {}, { x: 5000, y: 0, width: 900, height: 700 }, { x: 0, y: -400, width: 900, height: 700 },
    { x: 1900, y: 100, width: 900, height: 700 }, { x: NaN, y: 0, width: 900, height: 700 }, { x: "0", y: 0, width: 900, height: 700 }])
    assert.equal(place(lost), beside);
  const large = place({ x: 0, y: -10, width: 9000, height: 100 });
  assert.deepEqual(large, { x: 0, y: 0, width: 1920, height: 560 });
});

test("closing from the taskbar asks the page, everything else about the window is ordinary", t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const { native, pet, sent, calls, saved, state, open } = fixture({ prefs: { consoleMaximized: true } });
  assert.equal(native.show(), false);
  native.minimize(); native.close();
  const child = open();
  assert.equal(native.show("#f8f8fd"), true);
  assert.deepEqual(calls.splice(0), ["no menu", ["setBackgroundColor", "#f8f8fd"], "maximize", "show", "focus"]);
  child.minimized = true;
  native.show("url(evil)");
  assert.deepEqual(calls.splice(0), ["restore", "show", "focus"]);
  child.emit("focus"); child.emit("blur");
  assert.deepEqual(sent.splice(0), [["jkm-console-front", true], ["jkm-console-front", false]]);
  let prevented = 0;
  const close = () => child.emit("close", { preventDefault: () => prevented++ });
  close();
  assert.deepEqual([prevented, sent.splice(0)], [1, [["jkm-pet-action", "close-panel"]]]);
  state.quitting = true;
  close();
  assert.deepEqual([prevented, sent.length], [1, 0], "quitting never waits for the console");
  state.quitting = false;
  child.emit("moved"); child.emit("resized");
  t.mock.timers.tick(500);
  assert.deepEqual(saved, [{ consoleBounds: { x: 40, y: 50, width: 900, height: 700 }, consoleMaximized: false }]);
  native.close();
  assert.deepEqual([child.gone, native.window(), sent.splice(0)], [true, null, [["jkm-console-front", false]]]);
  const crashed = open();
  pet.emit("render-process-gone", {}, { reason: "crashed" });
  assert.deepEqual([crashed.gone, sent.splice(0)], [true, [["jkm-console-front", false]]], "no blank window after a crash");
  open().destroy();
  assert.deepEqual(sent, [["jkm-console-front", false], ["jkm-pet-action", "panel-gone"]], "a window that vanished is reported");
});

test("a key page needs a click that has just happened in the focused console", t => {
  t.mock.timers.enable({ apis: ["Date"], now: 1_000_000 });
  const { native, open } = fixture();
  assert.equal(native.clicked(), false);
  const child = open();
  child.focused = true;
  assert.equal(native.clicked(), false);
  child.webContents.emit("input-event", {}, { type: "mouseMove" });
  assert.equal(native.clicked(), false);
  child.webContents.emit("input-event", {}, { type: "mouseDown" });
  assert.equal(native.clicked(), true);
  child.focused = false;
  assert.equal(native.clicked(), false);
  child.focused = true;
  t.mock.timers.tick(5000);
  assert.equal(native.clicked(), false);
});
