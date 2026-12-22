import type { Figure } from "./modelPortrait";

export interface Placement { scale: number; x: number; y: number }
type Area = { width: number; height: number };

// Rigs are drawn on canvases of very different sizes, so a raw scale means
// nothing to a person. Offer her height as a share of the screen instead.
export const heights = { min: 12, max: 94 };
export const heightShare = (figure: Figure, scale: number, area: Area) => figure.canvas.height * scale / area.height * 100;
export const scaleFor = (figure: Figure, share: number, area: Area) => share / 100 * area.height / figure.canvas.height;

// Positions are measured from the middle of the work area. Keep the same margin
// as the desktop, so what is shown here is what she will do.
export function within(place: Placement, area: Area): Placement {
  const clamp = (value: number, edge: number) => Math.max(-edge, Math.min(edge, value));
  return { scale: place.scale, x: clamp(place.x, area.width / 2 - 42), y: clamp(place.y, area.height / 2 - 42) };
}

// Mirrors Live2DStage: the saved size describes the visible height, and a half
// body view enlarges the rig around the middle of what can be seen.
export function figureBox(figure: Figure, place: Placement, visible: number, area: Area) {
  const width = figure.canvas.width * place.scale / visible, height = figure.canvas.height * place.scale / visible;
  const left = area.width / 2 + place.x - width / 2, top = area.height / 2 + place.y - height * visible / 2;
  return {
    left: (left + figure.crop.x * width) / area.width, top: (top + figure.crop.y * height) / area.height,
    width: figure.crop.width * width / area.width, height: figure.crop.height * height / area.height,
    // Share of the drawn picture that stays above the crop line.
    shown: Math.max(0, Math.min(1, (visible - figure.crop.y) / figure.crop.height)),
  };
}
