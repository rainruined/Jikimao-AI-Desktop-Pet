import type { PetViewport } from "../types/pet";

// The scene remains in work-area coordinates across native window moves.
// Browsers, macOS and old preloads retain their regular viewport.
let view: PetViewport | null = window.petApi?.initialViewport ?? null;
const subscribers = new Set<() => void>();

window.petApi?.onViewport?.((next) => {
  view = next;
  for (const fn of subscribers) fn();
});

export function viewport() { return view; }
export function workArea() {
  return view?.area ?? { x: 0, y: 0, width: window.innerWidth, height: window.innerHeight };
}
export function onViewport(fn: () => void) {
  subscribers.add(fn);
  return () => { subscribers.delete(fn); };
}
// Compact Windows pets drag the already-painted surface. Keep scene coordinates
// unchanged in the renderer until button-up, even across several mouse events
// per frame. Callers place the model and refresh its head rect in the same task.
export function beginWindowDrag() {
  const move = window.petApi?.movePetWindow;
  const drop = window.petApi?.dropPetWindow;
  if (!view || !move || !drop) return null;
  let frame = 0, watchdog = 0, dx = 0, dy = 0;
  function stop() {
    if (frame) window.cancelAnimationFrame(frame);
    if (watchdog) window.clearTimeout(watchdog);
    frame = watchdog = 0;
  }
  const flush = () => {
    stop();
    move(dx, dy);
  };
  return {
    move(x: number, y: number) {
      dx = x;
      dy = y;
      if (!frame) {
        frame = window.requestAnimationFrame(flush);
        // Chromium may suspend paints when the transparent surface is occluded.
        // Keep dragging the last frame in that case, without a busy timer.
        watchdog = window.setTimeout(flush, 24);
      }
    },
    drop() {
      stop();
      const result = drop(dx, dy);
      if (result) view = result.view;
      return result;
    },
    cancel: stop,
  };
}
export function mouseInScene(event: MouseEvent) {
  // Native movement during a drag changes clientX/Y under a stationary pointer.
  if (!view) return { x: event.clientX, y: event.clientY };
  return { x: event.screenX - view.area.x, y: event.screenY - view.area.y };
}
// A saved default is measured from the middle of the screen, the same way the
// console reports a position. Without one she starts near the lower right.
export function homePosition(info: { initialXshift?: number; initialYshift?: number }) {
  const { width, height } = workArea();
  const { initialXshift: x = 0, initialYshift: y = 0 } = info;
  return x || y ? keepReachable(width / 2 + x, height / 2 + y) : { x: width * .82, y: height * .68 };
}
export function keepReachable(x: number, y: number) {
  if (!view) return { x, y };
  return {
    x: Math.max(42, Math.min(view.area.width - 42, x)),
    y: Math.max(42, Math.min(view.area.height - 42, y)),
  };
}
