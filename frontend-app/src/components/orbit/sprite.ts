import portrait from "./frames/idle.png";
import sheetUrl from "./frames/sheet.png";
import patches from "./frames/manifest.json";

export type Frame = "idle" | keyof typeof patches;
export type Zone = "head" | "body" | "tail";
export { portrait };

// A frame stores just the rectangle that differs from the base pose. The
// final 2 values give its source coordinates on the shared sprite sheet.
export function createSprite(host: HTMLElement) {
  const canvas = host.querySelector<HTMLCanvasElement>(".orbit-art")!;
  const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
  const base = new Image(), sheet = new Image();
  base.src = portrait;
  sheet.src = sheetUrl;
  let current: Frame | undefined;
  let angle = 0, translation = 0;

  function draw(name: Frame, turn: number, shift: number) {
    if (!base.naturalWidth || !base.complete) return;
    if (!sheet.complete || !sheet.naturalWidth) name = "idle";
    if (name !== current) {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(base, 0, 0);
      if (name !== "idle") {
        const [x, y, w, h, u, v] = patches[name];
        ctx.clearRect(x, y, w, h);
        ctx.drawImage(sheet, u, v, w, h, x, y, w, h);
      }
      current = name;
      canvas.dataset.frame = name;
    }
    if (turn !== angle || shift !== translation) {
      angle = turn;
      translation = shift;
      canvas.style.transform = "translateY(" + shift + "%) rotate(" + turn + "deg)";
    }
  }

  function zoneAt(x: number, y: number): Zone | undefined {
    if (!current || !host.contains(document.elementFromPoint(x, y))) return;
    // Undo the CSS pose before testing the actual alpha channel. This also
    // handles the rectangular viewport in the wardrobe's zoomed preview.
    const box = host.getBoundingClientRect();
    const edge = Math.min(box.width, box.height);
    if (!edge) return;
    const dx = x - box.left - box.width / 2;
    const dy = y - box.top - box.height * (.5 + translation / 100);
    const rad = angle * Math.PI / 180;
    const u = .5 + (dx * Math.cos(rad) + dy * Math.sin(rad)) / edge;
    const v = .5 + (dy * Math.cos(rad) - dx * Math.sin(rad)) / edge;
    if (u < 0 || v < 0 || u >= 1 || v >= 1) return;
    if (ctx.getImageData(u * canvas.width, v * canvas.height, 1, 1).data[3] < 32) return;
    if (v < .46) return "head";
    if (u > .63 && v > .675 && v < .81) return "tail";
    return "body";
  }
  return { draw, zoneAt };
}
