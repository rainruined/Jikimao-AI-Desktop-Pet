"use strict";

// The console is an ordinary window next to the pet. It has a taskbar button and
// can be moved, resized, minimised or covered by other programs, while the pet
// stays on the desktop. The pet's own page opens it and draws into it, so both
// always show the same character and there is no second copy to keep in step.
const FRAME = "jikimao-console";
const LEAST = { width: 560, height: 560 };
const REACHABLE = 120;

const shared = (a, b, from, size) => Math.min(a[from] + a[size], b[from] + b[size]) - Math.max(a[from], b[from]);

// Come back where the owner left it, unless that screen is gone. The top strip
// is what one drags, so that is the part which has to be in reach.
function consoleBounds(displays, saved, fallback) {
  if (!saved || !["x", "y", "width", "height"].every(key => Number.isFinite(saved[key]))) return fallback;
  const strip = { ...saved, height: 48 };
  const area = displays.map(display => display.workArea)
    .find(place => shared(place, strip, "x", "width") >= REACHABLE && shared(place, strip, "y", "height") >= 24);
  if (!area) return fallback;
  return {
    x: Math.round(saved.x), y: Math.max(area.y, Math.round(saved.y)),
    width: Math.round(Math.max(LEAST.width, Math.min(saved.width, area.width))),
    height: Math.round(Math.max(LEAST.height, Math.min(saved.height, area.height))),
  };
}

function createConsole(win, { screen, icon, beside, load, save, closing }) {
  const pet = win.webContents;
  let child = null, leaving = false, shown = false, touched = 0, timer = null;
  const say = (channel, value) => { if (!win.isDestroyed() && !pet.isDestroyed()) pet.send(channel, value); };

  // Only the pet's own page may ask, for one empty page and one name.
  function decide({ url, frameName }) {
    if (url !== "about:blank" || frameName !== FRAME || child) return { action: "deny" };
    return {
      action: "allow",
      overrideBrowserWindowOptions: {
        ...consoleBounds(screen.getAllDisplays(), load().consoleBounds, beside()),
        minWidth: LEAST.width, minHeight: LEAST.height,
        show: false, frame: false, transparent: false, hasShadow: true,
        resizable: true, minimizable: true, maximizable: true, fullscreenable: false,
        focusable: true, alwaysOnTop: false, skipTaskbar: false,
        ...(icon ? { icon } : {}),
        webPreferences: { backgroundThrottling: true },
      },
    };
  }

  function remember() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (!child || child.isDestroyed() || child.isMinimized()) return;
      save({ consoleBounds: child.getNormalBounds(), consoleMaximized: child.isMaximized() });
    }, 400);
  }

  function close() {
    if (!child || child.isDestroyed()) return;
    leaving = true;
    child.destroy();
  }
  // Both windows are drawn by one page. Without it this one would stay blank.
  pet.on("render-process-gone", close);
  pet.on("did-create-window", (created, { frameName }) => {
    if (frameName !== FRAME) return created.destroy();
    child = created;
    leaving = shown = false;
    created.removeMenu();
    const page = created.webContents;
    page.setWindowOpenHandler(() => ({ action: "deny" }));
    // A file dropped on the window must not replace the page.
    page.on("will-navigate", event => event.preventDefault());
    page.on("input-event", (_event, input) => { if (["mouseDown", "keyDown", "rawKeyDown"].includes(input?.type)) touched = Date.now(); });
    created.on("focus", () => say("jkm-console-front", true));
    created.on("blur", () => say("jkm-console-front", false));
    for (const event of ["resized", "moved", "maximize", "unmaximize"]) created.on(event, remember);
    created.on("close", event => {
      if (leaving || closing()) return;
      // Alt+F4 and the taskbar ask the page first. It may hold something unsaved.
      event.preventDefault();
      say("jkm-pet-action", "close-panel");
    });
    created.on("closed", () => {
      if (child !== created) return;
      child = null;
      clearTimeout(timer);
      say("jkm-console-front", false);
      if (!leaving) say("jkm-pet-action", "panel-gone");
    });
  });

  return {
    decide,
    window: () => child,
    // A key page may only be opened by a click that has just happened here.
    clicked: () => Boolean(child && child.isFocused() && Date.now() - touched < 4000),
    show(color) {
      if (!child || child.isDestroyed()) return false;
      if (typeof color === "string" && /^#[0-9a-f]{6}$/i.test(color)) child.setBackgroundColor(color);
      if (child.isMinimized()) child.restore();
      if (!shown && load().consoleMaximized === true) child.maximize();
      shown = true;
      child.show();
      child.focus();
      return true;
    },
    minimize() { if (child && !child.isDestroyed()) child.minimize(); },
    close,
  };
}

module.exports = { FRAME, consoleBounds, createConsole };
