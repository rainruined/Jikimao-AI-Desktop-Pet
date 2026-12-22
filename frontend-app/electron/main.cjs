"use strict";

const path = require("path");
const fs = require("fs");
const net = require("net");
const { spawn } = require("child_process");
const {
  app,
  BrowserWindow,
  Menu,
  Tray,
  desktopCapturer,
  ipcMain,
  nativeImage,
  screen,
} = require("electron");

const { finiteBox, petBounds, petDisplay, createViewport, createInteraction, passesThrough } = require("./pet-window.cjs");
const { createConsole } = require("./console-window.cjs");
const { outfitMenus } = require("./outfit-menu.cjs");
const { setupAgy, page: agyPage } = require("./agy-pet.cjs");
const ui = require("./ui-language.cjs");
const { t } = ui;
const isMac = process.platform === "darwin";
const agyOnly = process.env.JIKIMAO_BRAIN === "agy" || process.env.JIKIMAO_AGY_ONLY === "1";
let agy;
if (agyOnly) {
  require("electron").protocol.registerSchemesAsPrivileged([{
    scheme: "jkm-model",
    privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true },
  }]);
}

// Resolve the legacy profile before applying any display language.
app.setName("极其猫");
let prefsPath;
const previewMode = process.env.JIKIMAO_DEV_PREVIEW === "1";
if (previewMode) {
  const profile = path.resolve(path.dirname(process.execPath), "..", ".runtime", "profile");
  fs.mkdirSync(profile, { recursive: true });
  app.setPath("userData", profile);
}
// Separate local-only renderer permissions and preferences from the API client.
if (agyOnly) {
  const profile = path.join(app.getPath("userData"), "agy-only");
  fs.mkdirSync(profile, { recursive: true });
  app.setPath("userData", profile);
}
if (previewMode) {
  const profile = app.getPath("userData");
  const dumps = path.join(profile, "crash-dumps");
  fs.mkdirSync(dumps, { recursive: true });
  app.setPath("sessionData", profile);
  app.setAppLogsPath(path.join(profile, "logs"));
  app.setPath("crashDumps", dumps);
}
if (process.platform === "win32") {
  app.setAppUserModelId(agyOnly ? "com.jikimao.agy" : "com.jikimao.desktop-pet");
}

// Windows can present an empty transparent layer even when WebGL has
// painted a complete frame. Only change composition in this application.
// Chromium reads this switch before app.ready. WebGL remains available.
const isWindows = process.platform === "win32";
if (isWindows && loadUiPrefs().compatComposition === true) {
  app.commandLine.appendSwitch("disable-gpu-compositing");
}

// Electron scopes the lock to the profile selected above. Only accept an
// activation from the same build, never commands or paths from another launch.
const portable = previewMode && !agyOnly && process.env.JIKIMAO_PORTABLE === "1";
const activation = isWindows && !agyOnly ? {
  client: portable ? "portable" : previewMode ? "preview" : "desktop",
  version: app.getVersion?.() ?? "",
} : undefined;
const gotLock = activation ? app.requestSingleInstanceLock(activation) : app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
  process.exit(0);
}

let mainWindow = null;
let tray = null;
let topGuard = null;
let cursorPollTimer = null;
let modelRect = null;
let forceIgnoreMouse = false;
let modifierHeld = false;
let fullscreenApp = false;
let inputPolicy = "direct";
const inputOptions = ["modifier", "fullscreen", "through", "direct"];
let overlayOpen = false;
let overlayMode = "pet";
let panelReady = false;
let pendingActivation = false;
let interaction = null;
let viewport = null;
// The console has a window of its own on Windows. See console-window.cjs.
let consoleWindow = null;
let petAway = false;
let pinned = true;
let rebuildTrayMenu = null;
const hoveringComponents = new Set();
const spawnedChildren = [];
let bootRunning = false;
let closingServices = false;

if (activation) {
  app.on("second-instance", (_event, _argv, _cwd, data) => {
    if (data?.client === activation.client && data.version === activation.version) activateDesktop();
  });
}

function activateDesktop() {
  if (closingServices) return;
  const win = mainWindow;
  if (consoleWindow?.show()) {
    pendingActivation = false;
    return;
  }
  // Coalesce launches during boot. The renderer may be about to open the
  // first-run dialog, which must take precedence over the regular console.
  if (!win || win.isDestroyed() || (!overlayOpen && !panelReady)) {
    pendingActivation = true;
    return;
  }
  pendingActivation = false;
  if (win.isMinimized()) win.restore();
  if (!win.isVisible()) win.showInactive();
  if (!overlayOpen) {
    // setPetMode will end click-through and enable focus when the panel mounts.
    win.webContents.send("jkm-pet-action", "open-panel");
  } else if (overlayMode === "error") {
    win.moveTop();
  } else if (!win.isFocused()) {
    // Preserve the open wizard, input draft, image, or unsaved editor.
    win.focus();
  }
}

let bootStatus = { phase: "booting", progress: 8, items: [] };

function loadLauncherConfig() {
  const candidates = [];
  if (process.env.PET_LAUNCHER_CONFIG) {
    candidates.push(process.env.PET_LAUNCHER_CONFIG);
  }
  candidates.push(path.join(path.dirname(process.execPath), "launcher.json"));
  candidates.push(path.join(__dirname, "..", "launcher.json"));

  for (const p of candidates) {
    try {
      if (p && fs.existsSync(p)) {
        return JSON.parse(fs.readFileSync(p, "utf8"));
      }
    } catch {
      // ignore invalid config
    }
  }
  return null;
}

const launcherConfig = agyOnly ? null : portable ? require("../portable.cjs") : loadLauncherConfig();

function currentBootStatus() {
  const { phase, progress } = bootStatus;
  const items = bootStatus.items.map(({ id, label, port, ready, error }) => {
    if (previewMode && id === "backend") label = t(portable ? "name" : "preview");
    return { id, label, ready, error: error ? t(error, { service: label, port }) : "" };
  });
  const pending = items.filter(item => !item.ready).map(item => item.label);
  let text;
  if (phase === "error") text = items.find(item => item.error)?.error || t("failed");
  else if (phase === "ready") text = t(items.length ? "welcome" : "ready");
  else if (items.length && !pending.length) text = t("almost");
  else text = t("starting", { services: pending.join(" · ") || t("name") });
  return { phase, progress, items, text, error: phase === "error" ? text : "" };
}

function emitBootStatus(next) {
  bootStatus = { ...next, items: next.items.map(item => ({ ...item })) };
  if (mainWindow && !mainWindow.isDestroyed()) {
    try {
      mainWindow.webContents.send("jkm-boot-status", currentBootStatus());
    } catch {
      // ignore before renderer ready
    }
  }
}

function checkPort(port, host = "127.0.0.1", timeoutMs = 400) {
  return new Promise((resolve) => {
    const sock = new net.Socket();
    let settled = false;
    const done = (ok) => {
      if (settled) return;
      settled = true;
      try {
        sock.destroy();
      } catch {
        // ignore
      }
      resolve(ok);
    };
    sock.setTimeout(timeoutMs);
    sock.once("connect", () => done(true));
    sock.once("timeout", () => done(false));
    sock.once("error", () => done(false));
    try {
      sock.connect(port, host);
    } catch {
      done(false);
    }
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

const localSession = require("./desktop-session.cjs");
const desktopSecret = portable ? require("node:crypto").randomBytes(32).toString("hex")
  : previewMode && !agyOnly && !process.env.VITE_DEV_SERVER_URL
  ? localSession.readDesktopSecret(app.getPath("userData")) : "";

// Verify that a new port belongs to the service launched for this instance
// before letting its renderer send any private session material.
async function serviceReady(svc) {
  if (!portable) return checkPort(svc.port);
  const expected = require("node:crypto").createHash("sha256").update(desktopSecret).digest("hex");
  return new Promise(resolve => {
    const req = require("node:http").get({
      host: "127.0.0.1", port: svc.port, path: "/local-startup", agent: false,
    }, response => {
      response.resume();
      resolve(response.statusCode === 204 && response.headers["x-jikimao-ready"] === expected);
    });
    req.setTimeout(600, () => req.destroy());
    req.on("error", () => resolve(false));
  });
}

function spawnHiddenService(spec, extraEnv) {
  if (!spec || !spec.exe || !fs.existsSync(spec.exe)) return null;
  let env = { ...process.env, ...(extraEnv || {}), ...(spec.env || {}) };
  if (portable) {
    for (const key of Object.keys(env)) if (/^OPENAI_/i.test(key)) delete env[key];
  }
  delete env.ELECTRON_RUN_AS_NODE;
  if (spec.id === "backend" && desktopSecret) env.JIKIMAO_DESKTOP_SESSION = desktopSecret;
  if (portable && spec.id === "backend") {
    // The installer sets the starting subtitles. Changing menus later must
    // never change which languages a character speaks on the next launch.
    env.JIKIMAO_INSTALL_LANGUAGE = ui.initialLanguage(app, undefined, launcherConfig.uiLanguage);
  }
  if (previewMode && spec.id === "voicevox") {
    const base = path.resolve(path.dirname(process.execPath), "..", ".runtime", "voicevox");
    env = require("./voicevox-plan.cjs").environmentForVoice(env, base);
    for (const name of ["APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"]) {
      fs.mkdirSync(env[name], { recursive: true });
    }
  }
  const child = spawn(spec.exe, spec.args || [], {
    cwd: spec.cwd && fs.existsSync(spec.cwd) ? spec.cwd : path.dirname(spec.exe),
    env,
    stdio: "ignore",
    windowsHide: true,
    detached: false,
  });
  child.on("error", () => {
    // handled by wait loop
  });
  spawnedChildren.push(child);
  return child;
}

async function ensureService(svc) {
  if (await serviceReady(svc)) {
    return { ok: true, skipped: true };
  }

  const tryLaunch = async (spec, timeoutSec) => {
    if (closingServices) return false;
    const child = spawnHiddenService(spec, svc.env);
    if (!child) return false;
    let exitedEarly = false;
    child.once("error", () => { exitedEarly = true; });
    child.once("exit", () => {
      exitedEarly = true;
    });
    const deadline = Date.now() + (timeoutSec || 90) * 1000;
    while (Date.now() < deadline) {
      if (await serviceReady(svc)) return true;
      if (exitedEarly) return false;
      await sleep(350);
    }
    try {
      child.kill();
    } catch {
      // ignore
    }
    return false;
  };

  if (previewMode && svc.id === "voicevox") {
    return require("./voicevox-plan.cjs").startVoice(svc, { checkPort, tryLaunch, closing: () => closingServices });
  }
  if (await tryLaunch(svc, svc.timeoutSec || 90)) {
    return { ok: true };
  }
  if (svc.fallback) {
    if (await tryLaunch(svc.fallback, svc.timeoutSec || 90)) {
      return { ok: true };
    }
  }
  return { ok: false, error: portable ? "serviceError" : "timeout" };
}

async function bootServices() {
  if (bootRunning) return;
  const services = Array.isArray(launcherConfig?.services) ? launcherConfig.services : [];
  if (services.length === 0) {
    emitBootStatus({ phase: "ready", progress: 100, items: [] });
    return;
  }

  bootRunning = true;
  const states = services.map((s) => ({
    id: s.id,
    label: s.label || s.id,
    port: s.port,
    ready: false,
    error: "",
  }));

  const recalc = () => {
    const doneCount = states.filter((s) => s.ready).length;
    const pct = Math.min(96, Math.round(12 + (doneCount / states.length) * 84));
    emitBootStatus({ phase: "booting", progress: pct, items: states });
  };

  // Fast pre-check: if everything is already running, skip splash immediately!
  const preChecks = await Promise.all(services.map(serviceReady));
  if (preChecks.every(Boolean)) {
    for (const st of states) st.ready = true;
    bootRunning = false;
    emitBootStatus({ phase: "ready", progress: 100, items: states });
    return;
  }

  preChecks.forEach((ok, idx) => {
    if (ok) states[idx].ready = true;
  });
  recalc();

  // Launch all remaining services in parallel (silently, zero CMD windows!)
  const results = await Promise.all(
    services.map(async (svc, idx) => {
      if (states[idx].ready) return { ok: true };
      // Local system voices and other providers remain usable if VOICEVOX is absent.
      if (previewMode && svc.id === "voicevox") {
        void ensureService(svc).catch(() => {});
        return { ok: true };
      }
      const res = await ensureService(svc);
      if (res.ok) {
        states[idx].ready = true;
        recalc();
      } else {
        states[idx].error = res.error || "failed";
      }
      return res;
    })
  );

  bootRunning = false;
  const firstErr = results.find((r) => !r.ok);
  if (firstErr) {
    emitBootStatus({
      phase: "error",
      progress: Math.round((states.filter((s) => s.ready).length / states.length) * 100),
      items: states,
    });
  } else {
    emitBootStatus({ phase: "ready", progress: 100, items: states });
  }
}

function applyHoverState() {
  // While she is shown in the console, nobody can touch her empty place on the desktop.
  const passthrough = forceIgnoreMouse || petAway || passesThrough(inputPolicy, {
    modifier: modifierHeld, fullscreen: fullscreenApp, dragging: hoveringComponents.has("live2d-drag"),
  });
  interaction?.({ mode: overlayMode, hover: hoveringComponents.size > 0, passthrough });
}

function setPetMode(mode) {
  const next = ["input", "panel", "studio", "image", "error"].includes(mode) ? mode : "pet";
  const changed = next !== overlayMode;
  overlayMode = next;
  overlayOpen = next !== "pet";
  if (changed) hoveringComponents.clear();
  if (!overlayOpen) applyHoverState();
  viewport?.mode(next);
  if (overlayOpen) applyHoverState();
}

function inputMenu() {
  return {
    label: t("mouse"),
    submenu: inputOptions.filter(key => !agyOnly || ["through", "direct"].includes(key))
      .map(key => ({
        label: t(key), type: "radio", checked: inputPolicy === key,
        click: () => {
          inputPolicy = key;
          forceIgnoreMouse = false;
          saveUiPrefs({ inputPolicy });
          applyHoverState();
          rebuildTrayMenu?.();
        },
      })),
  };
}

function displayMenuItems() {
  if (!isWindows) return [];
  return [{
    label: t("compatibility"),
    type: "checkbox", checked: loadUiPrefs().compatComposition === true,
    click: item => {
      saveUiPrefs({ compatComposition: Boolean(item.checked) });
      rebuildTrayMenu?.();
    },
  }, inputMenu()];
}

function pinMenuItem() {
  return {
    label: t("pin"), type: "checkbox", checked: pinned,
    click: (item) => {
      if (!mainWindow || mainWindow.isDestroyed()) return;
      pinned = Boolean(item.checked);
      stopTopGuard();
      mainWindow.setAlwaysOnTop(pinned, "floating");
      if (!agyOnly) startOptionalTopGuard();
      saveUiPrefs({ pinned });
      rebuildTrayMenu?.();
    },
  };
}

function startOptionalTopGuard() {
  if (topGuard || !mainWindow || process.platform !== "win32") return;
  const guardScript =
    process.env.PET_TOP_GUARD_SCRIPT || launcherConfig?.topGuard?.script || "";
  const pythonBin =
    process.env.PET_TOP_GUARD_PYTHON || launcherConfig?.topGuard?.python || "pythonw.exe";
  if (!guardScript || !fs.existsSync(guardScript)) return;
  try {
    const buf = mainWindow.getNativeWindowHandle();
    const hwnd = buf.length >= 8 ? buf.readBigUInt64LE(0).toString() : String(buf.readUInt32LE(0));
    const child = spawn(pythonBin, [guardScript, hwnd, ...(pinned ? [] : ["--unpinned"])], {
      stdio: ["ignore", "pipe", "ignore"],
      windowsHide: true,
    });
    if (child.stdout) {
      let rem = "";
      child.stdout.setEncoding("utf8");
      child.stdout.on("data", (chunk) => {
        if (child !== topGuard) return;
        rem += chunk;
        const lines = rem.split(/\r?\n/);
        rem = lines.pop() || "";
        for (const rawLine of lines) {
          const line = rawLine.trim();
          if (line === "INTERACT 1" || line === "INTERACT 0") {
            modifierHeld = line === "INTERACT 1";
            applyHoverState();
          } else if (line === "FULLSCREEN 1" || line === "FULLSCREEN 0") {
            fullscreenApp = line === "FULLSCREEN 1";
            applyHoverState();
          } else if (line === "GAZE 1" || line === "GAZE 0") {
            if (!mainWindow || mainWindow.isDestroyed()) continue;
            try {
              const pt = screen.getCursorScreenPoint();
              const wb = mainWindow.getBounds();
              mainWindow.webContents.send("jkm-gaze", {
                x: pt.x - wb.x,
                y: pt.y - wb.y,
                active: line === "GAZE 1",
              });
            } catch {
              // ignore transient display errors
            }
          }
        }
      });
    }
    const disconnected = () => {
      if (topGuard !== child) return;
      topGuard = null;
      modifierHeld = false;
      fullscreenApp = false;
      applyHoverState();
    };
    child.on("error", disconnected);
    child.on("exit", disconnected);
    topGuard = child;
  } catch {
    topGuard = null;
  }
}

function startNativeCursorHitTest() {
  if (cursorPollTimer) return;
  // Native OS cursor polling guarantees instant drag & right-click from frame 1
  // even before focus or while renderer initializes WASM/VAD.
  cursorPollTimer = setInterval(() => {
    if (!mainWindow || mainWindow.isDestroyed() || overlayOpen || forceIgnoreMouse) return;
    if (!modelRect) return;
    if (hoveringComponents.has("live2d-drag")) return;
    try {
      const pt = screen.getCursorScreenPoint();
      const wb = viewport?.snapshot().area ?? mainWindow.getBounds();
      const lx = pt.x - wb.x;
      const ly = pt.y - wb.y;
      const inside =
        lx >= modelRect.left &&
        lx <= modelRect.right &&
        ly >= modelRect.top &&
        ly <= modelRect.bottom;
      const had = hoveringComponents.has("live2d-model-native");
      if (inside !== had) {
        if (inside) hoveringComponents.add("live2d-model-native");
        else hoveringComponents.delete("live2d-model-native");
        applyHoverState();
      }
    } catch {
      // ignore transient display errors
    }
  }, 45);
}

function stopNativeCursorHitTest() {
  if (cursorPollTimer) {
    clearInterval(cursorPollTimer);
    cursorPollTimer = null;
  }
}

function stopTopGuard() {
  modifierHeld = false;
  fullscreenApp = false;
  applyHoverState();
  if (topGuard) {
    try {
      topGuard.kill();
    } catch {
      // ignore
    }
    topGuard = null;
  }
}

function resolveAppIconPath() {
  const candidates =
    process.platform === "win32"
      ? [
          path.join(__dirname, "..", "resources", "icon.ico"),
          path.join(__dirname, "..", "resources", "icon.png"),
        ]
      : [
          path.join(__dirname, "..", "resources", "icon.png"),
          path.join(__dirname, "..", "resources", "icon.ico"),
        ];
  return candidates.find((p) => fs.existsSync(p));
}

function createPetWindow() {
  const compact = process.platform === "win32";
  const prefs = loadUiPrefs();
  const display = petDisplay(screen, compact ? prefs.petDisplayId : undefined);
  const area = display.workArea;
  pinned = prefs.pinned !== false;
  const preferred = prefs.inputPolicy;
  if (compact) {
    // Older profiles only saved this value when the user picked a mode.
    inputPolicy = inputOptions.includes(preferred) ? preferred : "fullscreen";
    if (agyOnly && !["through", "direct"].includes(inputPolicy)) inputPolicy = "direct";
  }
  const iconPath = resolveAppIconPath();
  const win = new BrowserWindow({
    ...(compact ? petBounds(area, null, null, "pet") : area),
    show: false,
    title: t("name"),
    icon: iconPath,
    transparent: true,
    frame: false,
    resizable: false,
    hasShadow: false,
    skipTaskbar: true,
    alwaysOnTop: pinned,
    focusable: false,
    fullscreenable: false,
    maximizable: false,
    backgroundColor: "#00000000",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: agyOnly,
      ...(compact ? { backgroundThrottling: false } : {}),
      additionalArguments: [
        ...(compact ? ["--jikimao-compact"] : []),
        ...(agyOnly ? ["--jikimao-brain=agy"] : []),
        ...(previewMode ? ["--jikimao-preview"] : []),
        ...(compact && !agyOnly ? ["--jikimao-console-window"] : []),
        ...(portable ? ["--jikimao-local-port=" + launcherConfig.port] : []),
        ...(portable && launcherConfig.micAtStart ? ["--jikimao-start-mic"] : []),
      ],
      ...(agyOnly ? { devTools: false } : {}),
    },
  });

  mainWindow = win;
  win.on("page-title-updated", event => event.preventDefault());
  viewport = compact ? createViewport(win, screen, display, petDisplayId => saveUiPrefs({ petDisplayId })) : null;
  interaction = createInteraction(win, isMac);
  overlayOpen = false;
  overlayMode = "pet";
  hoveringComponents.clear();
  modelRect = null;
  if (pinned && !compact) win.setAlwaysOnTop(true, "floating");
  if (isMac) win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  applyHoverState();
  if (compact) win.on("focus", () => {
    setImmediate(() => {
      if (!win.isDestroyed() && win === mainWindow && ["pet", "error"].includes(overlayMode))
        applyHoverState();
    });
  });
  win.webContents.on("did-start-navigation", (_ev, _url, inPage, mainFrame) => {
    if (!mainFrame || inPage) return;
    // The page that drew the console is going away.
    consoleWindow?.close();
    petAway = false;
    panelReady = false;
    modelRect = null;
    hoveringComponents.clear();
    setPetMode("pet");
    viewport?.reset();
  });
  win.webContents.on("did-finish-load", () => {
    if (win.isDestroyed()) return;
    if (!win.isVisible()) win.showInactive();
    if (!agyOnly) startOptionalTopGuard();
    win.webContents.send("jkm-boot-status", currentBootStatus());
  });

  if (desktopSecret) {
    localSession.installSession(win, desktopSecret, portable ? launcherConfig.port : 12493,
      () => consoleWindow?.window()?.webContents.id);
  }
  petAway = false;
  consoleWindow = null;
  if (compact && !agyOnly) {
    consoleWindow = createConsole(win, { screen, icon: iconPath, beside: viewport.beside,
      load: loadUiPrefs, save: saveUiPrefs, closing: () => closingServices });
    win.webContents.setWindowOpenHandler(consoleWindow.decide);
  }
  const devUrl = process.env.VITE_DEV_SERVER_URL;
  if (agyOnly) {
    agy = setupAgy({ ipcMain, protocol: require("electron").protocol, win });
    void win.loadURL(agyPage);
  } else if (devUrl) {
    void win.loadURL(devUrl);
  } else {
    void win.loadFile(path.join(__dirname, "..", "dist", "index.html"));
  }

  win.on("closed", () => {
    stopNativeCursorHitTest();
    stopTopGuard();
    consoleWindow?.close();
    viewport = interaction = consoleWindow = null;
    mainWindow = null;
  });

  startNativeCursorHitTest();
}

function changeLanguage(value) {
  if (!ui.supported(value)) return;
  saveUiPrefs({ uiLanguage: value });
  if (ui.language() === value) return;
  ui.setLanguage(value);
  app.setName(t("name"));
  tray?.setToolTip(t("name"));
  rebuildTrayMenu?.();
  if (!mainWindow || mainWindow.isDestroyed()) return;
  mainWindow.setTitle(t("name"));
  agy?.refreshStatus();
  const page = mainWindow.webContents.getURL();
  for (const win of BrowserWindow.getAllWindows()) {
    if (win.isDestroyed() || (win !== mainWindow && (!page || win.webContents.getURL() !== page))) continue;
    win.webContents.send("jkm-ui-language", value);
    win.webContents.send("jkm-boot-status", currentBootStatus());
  }
}

function languageMenu() {
  return {
    label: t("language"),
    submenu: Object.entries(ui.languageNames).map(([code, label]) => ({
      label, type: "radio", checked: ui.language() === code, click: () => changeLanguage(code),
    })),
  };
}

function agyMenu() {
  const action = (name) => () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("jkm-pet-action", name);
    }
  };
  return Menu.buildFromTemplate([
    { label: t("name") + " · Antigravity", enabled: false },
    { label: t("toggleInput"), click: action("toggle-input") },
    { label: t("cancel"), click: action("agy-cancel") },
    languageMenu(),
    pinMenuItem(),
    ...displayMenuItems(),
    { label: t("reset"), click: action("reset-pos") },
    { type: "separator" },
    { label: t("quit"), click: () => app.quit() },
  ]);
}

function createTray() {
  const iconPath = resolveAppIconPath();
  const icon = iconPath ? nativeImage.createFromPath(iconPath) : nativeImage.createEmpty();
  tray = new Tray(icon);
  tray.setToolTip(t("name"));
  if (agyOnly) {
    rebuildTrayMenu = () => tray.setContextMenu(agyMenu());
    return rebuildTrayMenu();
  }

  if (isWindows) tray.on("click", activateDesktop);
  const sendAction = action => () => {
    if (mainWindow && !mainWindow.isDestroyed()) mainWindow.webContents.send("jkm-pet-action", action);
  };
  const rebuildMenu = () => {
    const menu = Menu.buildFromTemplate([
      { label: t("toggleInput"), click: sendAction("toggle-input") },
      { label: t("stopWatch"), click: sendAction("stop-watch") },
      { label: t("togglePill"), click: sendAction("toggle-pill") },
      { label: t("panel"), click: sendAction("open-panel") },
      languageMenu(),
      pinMenuItem(),
      ...displayMenuItems(),
      ...(!isWindows ? [{
        label: t(forceIgnoreMouse ? "restoreMouse" : "ignoreMouse"),
        click: () => {
          forceIgnoreMouse = !forceIgnoreMouse;
          applyHoverState();
          rebuildMenu();
        },
      }] : []),
      {
        label: t("reload"),
        click: () => mainWindow?.reload(),
      },
      {
        label: t("devTools"),
        click: () => {
          if (!mainWindow) return;
          mainWindow.webContents.openDevTools({ mode: "detach" });
        },
      },
      { type: "separator" },
      {
        label: t("quit"),
        click: () => app.quit(),
      },
    ]);
    tray.setContextMenu(menu);
  };
  rebuildTrayMenu = rebuildMenu;
  rebuildMenu();
}

function getUiPrefsPath() {
  return prefsPath ??= path.join(app.getPath("userData"), "ui-prefs.json");
}

function loadUiPrefs() {
  try {
    const p = getUiPrefsPath();
    if (fs.existsSync(p)) {
      const parsed = JSON.parse(fs.readFileSync(p, "utf8"));
      if (parsed && typeof parsed === "object") return parsed;
    }
  } catch {
    // ignore
  }
  return {};
}

function saveUiPrefs(patch) {
  try {
    const p = getUiPrefsPath();
    fs.mkdirSync(path.dirname(p), { recursive: true });
    const next = { ...loadUiPrefs(), ...(patch || {}) };
    fs.writeFileSync(p, JSON.stringify(next, null, 2), "utf8");
    return next;
  } catch {
    return patch || {};
  }
}

function setupIPC() {
  ipcMain.handle("jkm-get-ui-prefs", () => loadUiPrefs());
  ipcMain.on("jkm-save-ui-prefs", (_ev, patch) => {
    // A renderer saving an older snapshot must not undo a native menu choice.
    const { uiLanguage, inputPolicy, ...other } = patch || {};
    saveUiPrefs(other);
  });

  ipcMain.handle("jkm-get-boot-status", currentBootStatus);
  ipcMain.on("jkm-retry-boot", () => {
    if (!agyOnly) void bootServices();
  });

  ipcMain.on("update-component-hover", (_ev, componentId, isHovering) => {
    if (isHovering) {
      hoveringComponents.add(componentId);
    } else {
      hoveringComponents.delete(componentId);
      if (componentId === "live2d-drag") viewport?.cancelDrag();
    }
    applyHoverState();
  });

  const fromPet = ev => mainWindow && !mainWindow.isDestroyed() && ev.sender === mainWindow.webContents;
  ipcMain.on("jkm-ui-language-initial", ev => {
    ev.returnValue = ui.language();
  });
  ipcMain.on("jkm-set-ui-language", (ev, value) => {
    if (fromPet(ev) && ev.senderFrame && ev.senderFrame === ev.sender.mainFrame) changeLanguage(value);
  });
  ipcMain.on("jkm-viewport-initial", ev => {
    ev.returnValue = fromPet(ev) && viewport ? viewport.snapshot() : null;
  });
  const activeDrag = ev => fromPet(ev) && hoveringComponents.has("live2d-drag") && !overlayOpen;
  ipcMain.on("jkm-pet-move", (ev, dx, dy) => {
    if (activeDrag(ev)) viewport?.move(dx, dy);
  });
  ipcMain.on("jkm-pet-drop", (ev, dx, dy) => {
    let result = null;
    try {
      if (activeDrag(ev)) result = viewport?.move(dx, dy, true) ?? null;
    } finally {
      ev.returnValue = result;
    }
  });
  ipcMain.on("jkm-model-rect", (ev, rect, mesh) => {
    if (!fromPet(ev)) return;
    // Mesh-aware outfits use forwarded cursor events, not a rectangular hit box.
    modelRect = finiteBox(rect) && !mesh ? rect : null;
    if (!modelRect && hoveringComponents.delete("live2d-model-native")) applyHoverState();
    viewport?.model(rect);
  });
  ipcMain.on("jkm-bubble-rect", (ev, rect) => {
    if (fromPet(ev)) viewport?.bubble(rect);
  });
  ipcMain.on("jkm-set-overlay", (ev, open, mode, ready) => {
    if (!fromPet(ev) || !ev.senderFrame || ev.senderFrame !== ev.sender.mainFrame) return;
    panelReady = ready !== false;
    setPetMode(open ? (mode || "input") : "pet");
    if (pendingActivation) activateDesktop();
  });

  ipcMain.on("jkm-console", (ev, action, color) => {
    if (!fromPet(ev) || !ev.senderFrame || ev.senderFrame !== ev.sender.mainFrame) return;
    if (action === "show") consoleWindow?.show(color);
    else if (action === "minimize") consoleWindow?.minimize();
    else if (action === "close") consoleWindow?.close();
  });
  ipcMain.on("jkm-pet-away", (ev, away) => {
    if (!fromPet(ev) || !ev.senderFrame || ev.senderFrame !== ev.sender.mainFrame) return;
    petAway = away === true;
    applyHoverState();
  });

  ipcMain.on("jkm-clear-hover", () => {
    if (overlayOpen) return;
    viewport?.cancelDrag();
    const keepNative = hoveringComponents.has("live2d-model-native");
    hoveringComponents.clear();
    if (keepNative) hoveringComponents.add("live2d-model-native");
    applyHoverState();
  });

  ipcMain.on("set-ignore-mouse-events", (_ev, ignore) => {
    forceIgnoreMouse = Boolean(ignore);
    applyHoverState();
  });

  ipcMain.handle("jkm-get-screen-source", async () => {
    if (agyOnly) return null;
    try {
      const sources = await desktopCapturer.getSources({ types: ["screen"] });
      const primaryId = String(screen.getPrimaryDisplay().id);
      const primary = sources.find(source => source.display_id === primaryId);
      return primary?.id || (sources.length === 1 ? sources[0].id : null);
    } catch {
      return null;
    }
  });

  let peekEnabled = false;
  const localPet = (ev) => !agyOnly && process.platform === "win32" &&
    mainWindow && !mainWindow.isDestroyed() && ev.sender === mainWindow.webContents &&
    ev.senderFrame === ev.sender.mainFrame && ev.senderFrame?.url === agyPage;
  // The renderer may name a known provider. Never accept a URL, credentials
  // or any text from a model, role, form or imported project in this channel.
  const keyPages = new Map([
    ["gemini", "https://aistudio.google.com/apikey"],
    ["grok", "https://console.x.ai/team/default/api-keys"],
    ["deepseek", "https://platform.deepseek.com/api_keys"],
  ]);
  ipcMain.handle("jkm-open-key-page", async (ev, provider) => {
    const url = keyPages.get(provider);
    if (!url || !desktopSecret || !localPet(ev)) return false;
    if (consoleWindow?.window() ? !consoleWindow.clicked() : !mainWindow.isFocused() || overlayMode !== "panel") return false;
    try { await require("electron").shell.openExternal(url); return true; }
    catch { return false; }
  });
  ipcMain.handle("jkm-select-live2d", async (ev, folder) => {
    if (!desktopSecret || !localPet(ev) || typeof folder !== "boolean") return null;
    const options = folder
      ? { title: t("modelFolder"), buttonLabel: t("chooseFolder"), properties: ["openDirectory"] }
      : { title: t("modelFile"), buttonLabel: t("importFile"), properties: ["openFile"],
          filters: [{ name: t("modelFilter"), extensions: ["json", "zip"] }] };
    const result = await require("electron").dialog.showOpenDialog(consoleWindow?.window() ?? mainWindow, options);
    return !result.canceled && localPet(ev) ? result.filePaths[0] || null : null;
  });
  ipcMain.handle("jkm-set-window-peek", (ev, enabled) => {
    if (!localPet(ev) || typeof enabled !== "boolean") return false;
    peekEnabled = enabled;
    return true;
  });

  ipcMain.handle("jkm-window-peek-source", async (ev, hwnd) => {
    if (!localPet(ev) || !peekEnabled || typeof hwnd !== "string" || !/^[1-9]\d{0,19}$/.test(hwnd)) return null;
    try {
      // Enumerate identifiers only. Never obtain thumbnails of unrelated windows.
      const sources = await desktopCapturer.getSources({
        types: ["window"], thumbnailSize: { width: 0, height: 0 }, fetchWindowIcons: false,
      });
      const matches = sources.filter(({ id }) => /^window:\d+:\d+$/.test(id) && id.split(":")[1] === hwnd);
      return localPet(ev) && peekEnabled && matches.length === 1 ? matches[0].id : null;
    } catch {
      return null;
    }
  });

  ipcMain.on("jkm-pet-context-menu", (_ev, state) => {
    if (!mainWindow || mainWindow.isDestroyed()) return;
    if (agyOnly) return agyMenu().popup({ window: mainWindow });
    const s = state || {};
    const sendAction = (action) => {
      if (mainWindow && !mainWindow.isDestroyed()) {
        mainWindow.webContents.send("jkm-pet-action", action);
      }
    };
    const menu = Menu.buildFromTemplate([
      {
        label: t(s.inputOpen ? "hideInput" : "showInput"),
        click: () => sendAction("toggle-input"),
      },
      {
        label: t(s.watching ? "stopWatch" : "startWatch"),
        click: () => sendAction("toggle-watch"),
      },
      {
        label: t(s.micOn ? "mute" : "unmute"),
        click: () => sendAction("toggle-mic"),
      },
      {
        label: t(s.peekOn ? "stopPeek" : "startPeek"),
        click: () => sendAction("toggle-peek"),
      },
      {
        label: t(s.showPill === false ? "showPill" : "hidePill"),
        click: () => sendAction("toggle-pill"),
      },
      { type: "separator" },
      pinMenuItem(),
      ...displayMenuItems(),
      ...outfitMenus(s.outfits, sendAction),
      {
        label: t("panel"),
        click: () => sendAction("open-panel"),
      },
      languageMenu(),
      {
        label: t("reset"),
        click: () => sendAction("reset-pos"),
      },
      {
        label: t("reload"),
        click: () => mainWindow?.reload(),
      },
      { type: "separator" },
      {
        label: t("quit"),
        click: () => app.quit(),
      },
    ]);
    menu.popup({ window: mainWindow, callback: () => setImmediate(applyHoverState) });
  });

  ipcMain.on("jkm-quit", () => app.quit());
}

app.whenReady().then(() => {
  ui.setLanguage(ui.initialLanguage(app, loadUiPrefs().uiLanguage, portable && launcherConfig.uiLanguage));
  app.setName(t("name"));
  if (agyOnly) emitBootStatus({ phase: "ready", progress: 100, items: [] });
  setupIPC();
  createPetWindow();
  createTray();
  if (!agyOnly) void bootServices();
});

app.on("before-quit", () => {
  closingServices = true;
  agy?.close();
  if (agyOnly) return;
  stopTopGuard();
  for (const child of spawnedChildren) {
    try {
      if (child.pid && child.exitCode === null && child.signalCode === null && !child.killed) child.kill();
    } catch {
      // ignore
    }
  }
});

app.on("window-all-closed", () => {
  if (agyOnly || !isMac) app.quit();
});
