import type { Live2DModelInfo } from "../types/pet";

export type Framing = "full" | "half";
type Rig = Pick<Live2DModelInfo, "name" | "url" | "imported">;
const choices = new Map<string, Framing>();
const listeners = new Set<() => void>();

// Each outfit has a different canvas. The small built-in forms stay uncropped.
export function canFrame(model?: Rig | null): model is Rig {
  return !!model?.name && model.url !== "builtin:orbit" && (model.name !== "jikimao" || !!model.imported);
}

export function getFraming(model: Rig): Framing {
  if (!canFrame(model)) return "full";
  const saved = choices.get(model.name);
  if (saved) return saved;
  try {
    return localStorage.getItem("jikimao-frame:" + model.name) === "half" ? "half" : "full";
  } catch {
    return "full";
  }
}

export function setFraming(model: Rig, frame: Framing) {
  if (!canFrame(model) || getFraming(model) === frame) return;
  choices.set(model.name, frame);
  try {
    localStorage.setItem("jikimao-frame:" + model.name, frame);
  } catch { /* Keep the selection for this session when storage is unavailable. */ }
  for (const update of listeners) update();
}

export function subscribeFraming(update: () => void) {
  listeners.add(update);
  return () => { listeners.delete(update); };
}

// Fractions use the unscaled Cubism canvas, including empty space above the hair.
export function visibleFraction(model: Rig, frame: Framing) {
  if (frame !== "half" || !canFrame(model)) return 1;
  return model.name === "GrokChan" ? .59 : .56;
}

// The slider and saved scale describe the visible height, in either framing.
// The actual rig is magnified about the midpoint of its visible portion.
export function frameTransform(scale: number, fraction: number) {
  return { scale: scale / fraction, anchorY: fraction / 2 };
}

export function insideFrame(x: number, y: number, fraction: number) {
  return x >= 0 && x <= 1 && y >= 0 && y <= fraction;
}

// Cubism resets WebGL scissor/stencil state. Clip its own canvas, so the
// caption and other controls below the waist stay visible and clickable.
export function canvasCrop(fraction: number, bottom: number) {
  return fraction === 1 ? "" : "inset(0 0 calc(100% - " + Math.max(0, bottom) + "px) 0)";
}
