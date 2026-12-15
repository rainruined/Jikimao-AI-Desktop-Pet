"use strict";

const { contextBridge, ipcRenderer } = require("electron");

const agy = process.argv.includes("--jikimao-brain=agy");
function subscribe(channel, callback) {
  const listener = (_event, value) => callback(value);
  ipcRenderer.on(channel, listener);
  return () => ipcRenderer.removeListener(channel, listener);
}

contextBridge.exposeInMainWorld("petApi", {
  brainMode: agy ? "agy" : "api",
  // Consult the running process again on reload. Launch arguments are immutable.
  uiLanguage: ipcRenderer.sendSync("jkm-ui-language-initial"),
  setUiLanguage: language => ipcRenderer.send("jkm-set-ui-language", language),
  onUiLanguage: cb => subscribe("jkm-ui-language", cb),
  previewMode: process.argv.includes("--jikimao-preview"),
  micAtStart: process.argv.includes("--jikimao-start-mic"),
  localPort: Number(process.argv.find(arg => /^--jikimao-local-port=[0-9]{5}$/.test(arg))?.split("=")[1]) || undefined,
  ...(agy ? {
    agySend: (text) => ipcRenderer.invoke("agy:send", text),
    agyCancel: () => ipcRenderer.invoke("agy:cancel"),
    onAgyText: (cb) => subscribe("agy:text", cb),
    onAgyStatus: (cb) => subscribe("agy:status", cb),
    getAgyModelRoot: () => ipcRenderer.invoke("agy:model"),
  } : {}),
  updateComponentHover: (componentId, isHovering) => {
    ipcRenderer.send("update-component-hover", componentId, isHovering);
  },
  ...(process.argv.includes("--jikimao-compact") ? {
    initialViewport: ipcRenderer.sendSync("jkm-viewport-initial"),
    movePetWindow: (dx, dy) => ipcRenderer.send("jkm-pet-move", dx, dy),
    dropPetWindow: (dx, dy) => ipcRenderer.sendSync("jkm-pet-drop", dx, dy),
    onViewport: (cb) => subscribe("jkm-pet-viewport", cb),
    updateBubbleRect: (rect) => ipcRenderer.send("jkm-bubble-rect", rect || null),
  } : {}),
  updateModelRect: (rect, mesh = false) => {
    ipcRenderer.send("jkm-model-rect", rect || null, Boolean(mesh));
  },
  setOverlayOpen: (open, mode) => {
    ipcRenderer.send("jkm-set-overlay", Boolean(open), mode);
  },
  clearHover: () => {
    ipcRenderer.send("jkm-clear-hover");
  },
  setIgnoreMouseEvents: (ignore) => {
    ipcRenderer.send("set-ignore-mouse-events", ignore);
  },
  showPetContextMenu: (state) => {
    ipcRenderer.send("jkm-pet-context-menu", state || {});
  },
  selectLive2D: (folder) => ipcRenderer.invoke("jkm-select-live2d", folder),
  onPetAction: (cb) => {
    const handler = (_ev, action) => cb(action);
    ipcRenderer.on("jkm-pet-action", handler);
    return () => ipcRenderer.removeListener("jkm-pet-action", handler);
  },
  onGaze: (cb) => {
    const handler = (_ev, payload) => cb(payload);
    ipcRenderer.on("jkm-gaze", handler);
    return () => ipcRenderer.removeListener("jkm-gaze", handler);
  },
  getUiPrefs: () => ipcRenderer.invoke("jkm-get-ui-prefs"),
  saveUiPrefs: (patch) => ipcRenderer.send("jkm-save-ui-prefs", patch || {}),
  getBootStatus: () => ipcRenderer.invoke("jkm-get-boot-status"),
  onBootStatus: (cb) => {
    const handler = (_ev, status) => cb(status);
    ipcRenderer.on("jkm-boot-status", handler);
    return () => ipcRenderer.removeListener("jkm-boot-status", handler);
  },
  retryBoot: () => ipcRenderer.send("jkm-retry-boot"),
  setWindowPeek: (enabled) => ipcRenderer.invoke("jkm-set-window-peek", enabled),
  getPeekWindowId: (hwnd) => ipcRenderer.invoke("jkm-window-peek-source", hwnd),
  getScreenSourceId: () => ipcRenderer.invoke("jkm-get-screen-source"),
  quitApp: () => ipcRenderer.send("jkm-quit"),
});
