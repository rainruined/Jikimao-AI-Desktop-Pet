import type { Figure } from "./modelPortrait";

// Only the character on the desktop has a live rig. Keep one small bust of
// everyone who has been there so the switcher can show faces, and one whole
// figure of the latest few so a switch does not start with an empty page. The
// pictures stay in this browser profile and are never sent to the server.
const key = "jikimao.avatars.v1";
const limit = 24;
const side = 240;
const figureKey = "jikimao.figures.v1";
const figureLimit = 6;
const figureHeight = 940;
type Saved = Record<string, { src: string; at: number }>;
const listeners = new Set<() => void>();
let cache: Saved | undefined;

const picture = (src: unknown, size: number): src is string =>
  typeof src === "string" && src.length < size && /^data:image\/(?:png|webp);base64,[\w+/=]+$/.test(src);
const usable = (src: unknown): src is string => picture(src, 90_000);

function all(): Saved {
  if (cache) return cache;
  cache = {};
  try {
    const data = JSON.parse(window.localStorage.getItem(key) || "{}");
    for (const [id, item] of Object.entries(data as Saved)) {
      if (usable(item?.src) && Number.isFinite(item.at)) cache[id] = { src: item.src, at: item.at };
    }
  } catch { /* Faces are optional. Fall back to initials. */ }
  return cache;
}

export const avatarFor = (id: string): string | undefined => Object.hasOwn(all(), id) ? all()[id].src : undefined;
export function subscribeAvatars(notify: () => void) {
  listeners.add(notify);
  return () => { listeners.delete(notify); };
}

// A portrait is cropped to the drawn figure. Tall forms carry head and
// shoulders in the top third, and the rounder she is drawn the bigger her head.
export function bust(width: number, height: number, centre = width / 2) {
  const share = Math.max(.3, Math.min(.64, .3 + (1.8 - height / width) * .75));
  const size = Math.min(width, height * share);
  return { x: Math.max(0, Math.min(width - size, centre - size / 2)), y: 0, size };
}

// A tail or long sleeves pull the outline to one side. Centre on the head itself.
export function balance(alpha: (x: number, y: number) => number, width: number, height: number) {
  let mass = 0, moment = 0;
  for (let y = 0; y < height; ++y) for (let x = 0; x < width; ++x) {
    const a = alpha(x, y);
    mass += a; moment += a * (x + .5);
  }
  return mass ? moment / mass / width : .5;
}
function headCentre(image: HTMLImageElement, size: number) {
  const width = 72, height = 40;
  const probe = document.createElement("canvas");
  probe.width = width; probe.height = height;
  const ctx = probe.getContext("2d", { willReadFrequently: true });
  if (!ctx) return image.naturalWidth / 2;
  ctx.drawImage(image, 0, 0, image.naturalWidth, size * .6, 0, 0, width, height);
  const { data } = ctx.getImageData(0, 0, width, height);
  return balance((x, y) => data[(y * width + x) * 4 + 3], width, height) * image.naturalWidth;
}

export function keepAvatar(id: string, src: string) {
  if (!id || !usable(src)) return;
  const known = all();
  if (known[id]?.src === src) return;
  known[id] = { src, at: Date.now() };
  const stale = Object.keys(known).sort((a, b) => known[b].at - known[a].at).slice(limit);
  for (const old of stale) delete known[old];
  try { window.localStorage.setItem(key, JSON.stringify(known)); } catch { /* This session only. */ }
  for (const notify of listeners) notify();
}

type SavedFigure = Figure & { model: string; at: number };
let figures: Record<string, SavedFigure> | undefined;
const share = (value: unknown) => typeof value === "number" && value >= 0 && value <= 1;
function savedFigures() {
  if (figures) return figures;
  figures = {};
  try {
    const data = JSON.parse(window.localStorage.getItem(figureKey) || "{}");
    for (const [id, item] of Object.entries(data as Record<string, SavedFigure>)) {
      const { src, canvas, crop, model, at } = item ?? {};
      if (picture(src, 260_000) && canvas?.width > 0 && canvas.height > 0 && Number.isFinite(at) && typeof model === "string" &&
          crop && share(crop.x) && share(crop.y) && crop.width > 0 && share(crop.width) && crop.height > 0 && share(crop.height))
        figures[id] = { src, canvas, crop, model, at };
    }
  } catch { /* Optional, like the faces. */ }
  return figures;
}
// The switcher may check whether a portrait exists. The stage must also know
// the confirmed outfit, as a character can change without opening the console.
export const hasFigure = (id: string) => Object.hasOwn(savedFigures(), id);
export function figureFor(id: string, model: string | undefined): Figure | undefined {
  if (!id || !model || !hasFigure(id)) return;
  const found = savedFigures()[id];
  return found.model === model ? found : undefined;
}
const pending = new Map<string, HTMLImageElement>();
export function keepFigure(id: string, figure: Figure, model: string) {
  if (!id || !model || !picture(figure.src, 260_000)) return;
  pending.delete(id);
  const known = savedFigures();
  const { src, canvas, crop } = figure;
  known[id] = { src, canvas, crop, model, at: Date.now() };
  for (const old of Object.keys(known).sort((a, b) => known[b].at - known[a].at).slice(figureLimit)) delete known[old];
  try { window.localStorage.setItem(figureKey, JSON.stringify(known)); } catch { /* This session only. */ }
  for (const notify of listeners) notify();
}

// For someone who was erased. A character who may still come back keeps her pictures.
export function forgetPictures(id: string) {
  pending.delete(id);
  const faces = all(), whole = savedFigures();
  if (!Object.hasOwn(faces, id) && !Object.hasOwn(whole, id)) return;
  delete faces[id];
  delete whole[id];
  try {
    window.localStorage.setItem(key, JSON.stringify(faces));
    window.localStorage.setItem(figureKey, JSON.stringify(whole));
  } catch { /* This session only. */ }
  for (const notify of listeners) notify();
}

function shrink(image: HTMLImageElement, height: number) {
  const scale = Math.min(1, height / image.naturalHeight);
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
  const ctx = canvas.getContext("2d");
  if (!ctx) return "";
  ctx.imageSmoothingQuality = "high";
  ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
  return canvas.toDataURL("image/webp", .8);
}

export async function rememberFigure(id: string, figure: Figure, model: string) {
  if (!id || !model) return;
  const image = new Image();
  pending.set(id, image);
  try {
    image.src = figure.src;
    await image.decode();
    if (pending.get(id) !== image) return;
  } finally {
    if (pending.get(id) === image) pending.delete(id);
  }
  keepFigure(id, { ...figure, src: shrink(image, figureHeight) }, model);
  const { naturalWidth: width, naturalHeight: height } = image;
  if (!(width > 0 && height > 0)) return;
  const { x, y, size } = bust(width, height, headCentre(image, bust(width, height).size));
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = side;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.imageSmoothingQuality = "high";
  // Leave a little air above ears, ribbons and crowns.
  const air = side * .06;
  ctx.drawImage(image, x, y, size, size, air / 2, air, side - air, side - air);
  keepAvatar(id, canvas.toDataURL("image/webp", .86));
}
