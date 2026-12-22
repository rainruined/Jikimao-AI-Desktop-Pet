"use strict";

// Positions saved by earlier releases are relative to the desktop work area.
// Keep those coordinates stable while moving only a small native window.
// Electron screen, BrowserWindow bounds and pointer positions all use DIPs.
const clamp = (value, min, max) => Math.max(min, Math.min(value, max));

function finiteBox(box) {
  return box && ["left", "right", "top", "bottom"].every(k => Number.isFinite(box[k])) &&
    box.right > box.left && box.bottom > box.top;
}

function panelSide(area, model) {
  return finiteBox(model) && model.left + model.right >= area.width ? "left" : "right";
}

function petBounds(area, model, bubble, mode) {
  const { x, y, width: w, height: h } = area;
  const frame = (left, top, width, height) => {
    const cw = clamp(Math.ceil(width), 1, w);
    const ch = clamp(Math.ceil(height), 1, h);
    return { x: x + clamp(Math.floor(left), 0, w - cw), y: y + clamp(Math.floor(top), 0, h - ch),
      width: cw, height: ch };
  };
  // The console is a single opaque surface. Do not leave a transparent
  // desktop-sized mouse target around it, or resize between its pages.
  if (mode === "panel" || mode === "studio") {
    const width = Math.max(1, Math.min(w - 24, 1152));
    const height = Math.max(1, Math.min(h - 24, 752));
    const left = panelSide(area, model) === "left";
    const edge = finiteBox(bubble) ? bubble : model;
    let x = (w - width) / 2;
    if (finiteBox(edge)) {
      if (left) x = Math.min(x, edge.left - width - 20);
      else x = Math.max(x, edge.right + 20);
    }
    return frame(clamp(x, 12, w - width - 12), (h - height) / 2, width, height);
  }
  if (mode === "image") {
    const width = Math.min(w - 24, 1440), height = Math.min(h - 24, 940);
    return frame((w - width) / 2, (h - height) / 2, width, height);
  }
  if (!finiteBox(model)) {
    const width = 448;
    const height = 350;
    return frame((w - width) / 2, (h - height) / 2, width, height);
  }

  const pad = 18;
  // The WebGL surface in a transparent HWND is discarded by a native
  // resize. Keep a 310px caption plus its margins on the roomier side, even
  // between lines. Only oversized content (e.g. an image) needs more space.
  const caption = 310 + 12;
  const leftSide = panelSide(area, model) === "left";
  // Leave a second line for the offline examples or a retained draft notice.
  const topPad = Math.max(mode === "input" ? 158 : 60,
    Math.ceil(122 - (model.bottom - model.top) * .16));
  let l = model.left - (leftSide ? caption : pad);
  let r = model.right + (leftSide ? pad : caption);
  let t = model.top - topPad;
  let b = Math.max(model.bottom + pad, t + 226);
  // Keep the outer dimensions constant when the pet approaches the edge.
  // Ensure the column remains available at very small zoom levels.
  if (leftSide) l = Math.min(l, r - 416);
  else r = Math.max(r, l + 416);
  if (finiteBox(bubble)) {
    l = Math.min(l, bubble.left - 12);
    t = Math.min(t, bubble.top - 12);
    r = Math.max(r, bubble.right + 12);
    b = Math.max(b, bubble.bottom + 12);
  }
  if (mode === "error") {
    l = Math.min(l, r - 850);
    t = Math.min(t, b - 842);
  }
  const minWidth = 416, minHeight = 226;
  const width = Math.min(Math.max(minWidth, r - l), Math.max(1, w - 8));
  const height = Math.min(Math.max(minHeight, b - t), Math.max(1, h - 8));
  return frame(l, t, width, height);
}

function petDisplay(screen, id) {
  return (id != null && screen.getAllDisplays().find(d => d.id === id)) || screen.getPrimaryDisplay();
}

// On Windows at 125% scaling, Electron setPosition reads the rounded
// outer DIP size then encloses it in pixels again. This can grow a window
// on every move. Start from the last *requested* bounds and keep the HWND
// at the same physical size even where the scaled edges straddle a pixel.
function translatedFrame(win, screen, frame, pixels) {
  for (const [pos, size] of [["x","width"],["y","height"]]) {
    const start = frame[pos], length = frame[size];
    let matched = false;
    for (const shift of [0, -1, 1, -2, 2, -3, 3]) {
      frame[pos] = start + shift;
      frame[size] = length;
      const actual = screen.dipToScreenRect(win, frame)[size];
      if (actual !== pixels[size]) {
        frame[size] += Math.sign(pixels[size] - actual);
        if (screen.dipToScreenRect(win, frame)[size] !== pixels[size]) continue;
      }
      matched = true;
      break;
    }
    if (!matched) {
      frame[pos] = start;
      frame[size] = length;
    }
  }
  return frame;
}

function createViewport(win, screen, display = screen.getPrimaryDisplay(), onDisplay) {
  let area = display.workArea;
  let drag = null, crop = null;
  let model = null, bubble = null, mode = "pet";
  let last = "";
  function snapshot() {
    const rect = win.getContentBounds();
    return { area, left: rect.x - area.x, top: rect.y - area.y, width: rect.width, height: rect.height,
      panelSide: panelSide(area, model) };
  }
  function layout(force = false, notify = true) {
    if (win.isDestroyed() || drag) return;
    const consoleOpen = mode === "studio" || mode === "panel";
    if (consoleOpen && !force && last === "console") return;
    const desired = petBounds(area, model, bubble, mode);
    const key = JSON.stringify([area, desired, panelSide(area, model)]);
    if (!force && key === last) return;
    last = consoleOpen ? "console" : key;
    crop = desired;
    const bounds = win.getBounds();
    if (Object.keys(desired).some(k => desired[k] !== bounds[k])) win.setBounds(desired, false);
    if (notify && !win.webContents.isDestroyed()) win.webContents.send("jkm-pet-viewport", snapshot());
  }
  // During a drag the last composited frame travels with the HWND. Moving
  // PIXI too would apply the same delta twice until the next IPC round trip.
  // Defer the caption-side switch and all crop changes until the drop.
  function move(dx, dy, commit = false) {
    if (mode !== "pet" || !model || win.isDestroyed() ||
        ![dx, dy].every(n => Number.isFinite(n) && Math.abs(n) < 1000000)) return null;
    if (!drag) {
      const start = crop || win.getBounds();
      drag = { start, pixels: screen.dipToScreenRect?.(win, start), x: 0, y: 0 };
    }
    const cx = Math.round((model.left + model.right) / 2) + area.x;
    const cy = Math.round((model.top + model.bottom) / 2) + area.y;
    const point = { x: cx + Math.round(dx), y: cy + Math.round(dy) };
    const dest = screen.getDisplayNearestPoint(point);
    const a = dest.workArea;
    const x = clamp(point.x - a.x, 42, a.width - 42) + a.x - cx;
    const y = clamp(point.y - a.y, 42, a.height - 42) + a.y - cy;
    if (!commit) {
      if (x !== drag.x || y !== drag.y) {
        const frame = { ...drag.start, x: drag.start.x + x, y: drag.start.y + y };
        if (dest.scaleFactor !== display.scaleFactor) {
          // A real DPI transition should get one fresh, correctly scaled frame.
          win.setBounds(frame, false);
        } else if (drag.pixels && !Number.isInteger(display.scaleFactor)) {
          win.setBounds(translatedFrame(win, screen, frame, drag.pixels), false);
        } else {
          win.setPosition(frame.x, frame.y, false);
        }
        drag.x = x;
        drag.y = y;
      }
      return;
    }
    drag = null;
    const tx = x + area.x - a.x, ty = y + area.y - a.y;
    model = { left: model.left + tx, right: model.right + tx,
      top: model.top + ty, bottom: model.bottom + ty };
    bubble = null;
    const changed = display.id !== dest.id;
    display = dest;
    area = a;
    // Return this frame with the drop instead of posting a later viewport
    // update. The renderer commits stage and model in one synchronous task.
    layout(true, false);
    if (changed) onDisplay?.(dest.id);
    return { dx: tx, dy: ty, view: snapshot() };
  }
  function cancelDrag() {
    if (!drag) return;
    drag = null;
    layout(true);
  }
  function metrics() {
    display = petDisplay(screen, display.id);
    const next = display.workArea;
    if (["x", "y", "width", "height"].every(k => next[k] === area[k])) return;
    drag = null;
    area = next;
    layout(true);
  }
  const events = ["display-metrics-changed", "display-removed", "display-added"];
  for (const event of events) screen.on(event, metrics);
  win.once("closed", () => {
    for (const event of events) screen.removeListener(event, metrics);
  });
  return {
    snapshot, move, cancelDrag,
    // Where a console window leaves the pet uncovered.
    beside: () => petBounds(area, model, bubble, "panel"),
    model(box) {
      if (drag) return;
      // Keep the last crop during an outfit swap so the window never flashes at screen center.
      if (!finiteBox(box)) return;
      // A caption from the previous location must not stretch the frame
      // across the desktop while the renderer is following a drag.
      if (model && ["left", "top", "right", "bottom"].some(k => model[k] !== box[k])) bubble = null;
      model = box;
      layout();
    },
    bubble(box) { if (!drag) { bubble = finiteBox(box) ? box : null; layout(); } },
    mode(value) {
      if (mode !== value) drag = null;
      mode = value;
      layout();
    },
    reset() { drag = null; bubble = null; mode = "pet"; layout(true); },
  };
}

// Never make the native pet keyboard-focusable just because the pointer crossed
// the avatar, bubble, control strip, or an old React component during teardown.
// The avatar and the rest of the user's desktop have separate input rules.
// Never intercept a shortcut. Only the renderer controls and a deliberate
// touch of the pet may turn click-through off.
function passesThrough(policy, { modifier, fullscreen, dragging } = {}) {
  if (dragging) return false;
  if (policy === "through") return true;
  if (policy === "modifier") return !modifier;
  if (policy === "fullscreen") return Boolean(fullscreen);
  return false;
}

function createInteraction(win, isMac) {
  let keyboard = false;
  let ignoring;
  return function apply({ mode, hover, passthrough }) {
    if (win.isDestroyed()) return;
    const wantsFocus = ["input", "panel", "studio", "image"].includes(mode);
    // A startup failure is clickable but was never an explicit keyboard request.
    const ignore = mode === "pet" && (passthrough || !hover);
    if (ignore !== ignoring) {
      if (!isMac && ignore) win.setIgnoreMouseEvents(true, { forward: true });
      else win.setIgnoreMouseEvents(ignore);
      ignoring = ignore;
    }
    if (wantsFocus === keyboard) {
      // A native menu or a full-screen transition can activate an HWND
      // behind Electron's back. Do not send keys or focus another program.
      if (!keyboard && !isMac && win.isFocused()) {
        win.setFocusable(false);
        if (win.isFocused()) win.blur();
      }
      return;
    }
    keyboard = wantsFocus;
    if (!keyboard && win.isFocused()) win.blur();
    win.setFocusable(keyboard);
    win.setSkipTaskbar(true);
    // Only an explicit user action can ask for focus. Once the user switches to
    // another application, hover traffic must not bring the pet back to front.
    if (keyboard && !win.isFocused()) win.focus();
  };
}

module.exports = { finiteBox, petBounds, petDisplay, createViewport, createInteraction, passesThrough };
