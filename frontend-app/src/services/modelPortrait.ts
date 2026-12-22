import { Matrix, Renderer, RenderTexture } from "pixi.js";
import type { Application } from "pixi.js";
import type { Live2DModel } from "pixi-live2d-display-lipsyncpatch/cubism4";

// The drawn figure as fractions of its rig's canvas. The desktop page uses this
// to show where she really stands without moving or copying the live model.
export interface Figure {
  src: string;
  canvas: { width: number; height: number };
  crop: { x: number; y: number; width: number; height: number };
}

// Crop empty margins from imported rigs without a second readback or scaling.
function portraitPng(pixels: Uint8Array | Uint8ClampedArray, width: number, height: number) {
  let left = width, top = height, right = -1, bottom = -1;
  for (let y = 0, i = 3; y < height; ++y) {
    for (let x = 0; x < width; ++x, i += 4) {
      if (pixels[i] < 3) continue;
      left = Math.min(left, x);
      top = Math.min(top, y);
      right = Math.max(right, x);
      bottom = y;
    }
  }
  if (right < left) return;
  const canvas = document.createElement("canvas");
  canvas.width = right - left + 1;
  canvas.height = bottom - top + 1;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const image = ctx.createImageData(width, height);
  image.data.set(pixels);
  ctx.putImageData(image, -left, -top);
  const url = canvas.toDataURL("image/png");
  return url.startsWith("data:image/png;base64,") ? { src: url, left, top, width: canvas.width, height: canvas.height } : undefined;
}

/** One on-demand draw of the loaded rig only. No screen pixels, second Cubism instance or ticker. */
export function modelFigure(app: Application | null, model: Live2DModel | null): Figure | undefined {
  try {
    if (!app || !model || model.destroyed || model.parent !== app.stage) return;
    const renderer = app.renderer;
    if (!(renderer instanceof Renderer) || renderer.context.isLost || renderer.renderTexture.current) return;
    return readModel(renderer, model);
  } catch {
    // A lost context or an unreadable texture must not prevent opening settings.
    return undefined;
  }
}
export const modelPortrait = (app: Application | null, model: Live2DModel | null) => modelFigure(app, model)?.src;

function readModel(renderer: Renderer, model: Live2DModel) {
  const rig = model.internalModel;
  if (!rig || !Number.isFinite(rig.width) || !Number.isFinite(rig.height) || rig.width <= 0 || rig.height <= 0) return;
  // Undo the *existing* desktop transform in the projection instead of moving
  // or reparenting the rig. CSS half-body clipping never touches this texture.
  const scale = Math.min(704 / rig.width, 1064 / rig.height);
  const margin = 8;
  const width = Math.round(rig.width * scale) + margin * 2;
  const height = Math.round(rig.height * scale) + margin * 2;
  const transform = new Matrix(scale, 0, 0, scale, margin, margin).append(model.worldTransform.clone().invert());
  if (![transform.a, transform.b, transform.c, transform.d, transform.tx, transform.ty].every(Number.isFinite)) return;
  const { deltaTime } = model;
  const matrix = rig.drawingMatrix.clone();
  const { viewport } = rig;
  const { renderingToScreen } = renderer.objectRenderer;
  const projection = renderer.projection.transform;
  const texture = RenderTexture.create({ width, height, resolution: 1 });
  let pixels;
  try {
    // The plugin consumes this timer inside _render. A portrait must not
    // advance motion, gaze, lip sync or the pending expression by one frame.
    model.deltaTime = 0;
    renderer.render(model, { renderTexture: texture, transform, clear: true, skipUpdateTransform: true });
    pixels = renderer.extract.pixels(texture);
  } finally {
    model.deltaTime = deltaTime;
    rig.drawingMatrix.copyFrom(matrix);
    rig.viewport = viewport;
    renderer.objectRenderer.renderingToScreen = renderingToScreen;
    renderer.projection.transform = projection;
    try {
      renderer.renderTexture.bind();
    } finally {
      texture.destroy(true);
    }
  }
  const drawn = portraitPng(pixels, width, height);
  return drawn && {
    src: drawn.src, canvas: { width: rig.width, height: rig.height },
    crop: { x: (drawn.left - margin) / (rig.width * scale), y: (drawn.top - margin) / (rig.height * scale),
      width: drawn.width / (rig.width * scale), height: drawn.height / (rig.height * scale) },
  };
}
