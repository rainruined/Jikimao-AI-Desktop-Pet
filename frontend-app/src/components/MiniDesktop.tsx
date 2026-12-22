import { useRef, type KeyboardEvent, type PointerEvent } from "react";
import { t } from "../i18n";
import { visibleFraction } from "../services/framing";
import type { Figure } from "../services/modelPortrait";
import { figureBox, within, type Placement } from "../services/placement";
import { workArea } from "../services/petViewport";
import type { Live2DModelInfo } from "../types/pet";
import { useFraming } from "./FramingPicker";

// The pet's own window turns into this console while it is open, so she cannot
// be seen on the real desktop. This is the desktop in miniature: drag her here.
export function MiniDesktop({ figure, model, place, onMove }: {
  figure: Figure; model: Live2DModelInfo; place: Placement; onMove: (next: Placement) => void;
}) {
  const screen = useRef<HTMLDivElement>(null);
  const drag = useRef<{ id: number; x: number; y: number; from: Placement }>();
  const area = workArea();
  const visible = visibleFraction(model, useFraming(model));
  const box = figureBox(figure, place, visible, area);
  const move = (next: Placement) => onMove(within(next, area));

  function down(event: PointerEvent<HTMLButtonElement>) {
    if (event.button !== 0) return;
    event.currentTarget.setPointerCapture(event.pointerId);
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, from: place };
  }
  function slide(event: PointerEvent<HTMLButtonElement>) {
    const held = drag.current;
    if (!held || held.id !== event.pointerId || !screen.current) return;
    const ratio = area.width / screen.current.clientWidth;
    move({ ...held.from, x: held.from.x + (event.clientX - held.x) * ratio, y: held.from.y + (event.clientY - held.y) * ratio });
  }
  function nudge(event: KeyboardEvent) {
    const step = event.shiftKey ? 80 : 16;
    const by = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[event.key];
    if (!by) return;
    event.preventDefault();
    move({ ...place, x: place.x + by[0], y: place.y + by[1] });
  }
  return <div className="mini-desktop" ref={screen} data-mini-desktop style={{ aspectRatio: area.width + "/" + area.height }}>
    <button type="button" className="mini-pet" data-mini-pet aria-label={t("拖动或用方向键调整位置")}
      title={t("拖动或用方向键调整位置")}
      onPointerDown={down} onPointerMove={slide} onPointerUp={() => { drag.current = undefined; }}
      onLostPointerCapture={() => { drag.current = undefined; }} onKeyDown={nudge}
      style={{ left: box.left * 100 + "%", top: box.top * 100 + "%", width: box.width * 100 + "%", height: box.height * 100 + "%",
        clipPath: box.shown < 1 ? `inset(0 0 ${(1 - box.shown) * 100}% 0)` : undefined }}>
      <img src={figure.src} alt="" draggable={false}/>
    </button>
  </div>;
}
