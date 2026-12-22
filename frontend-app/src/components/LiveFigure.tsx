import { useEffect, useMemo, useRef, useState, type CSSProperties, type MutableRefObject } from "react";
import type { Figure } from "../services/modelPortrait";
import type { Outfit } from "../services/studio";
import type { Live2DModelInfo } from "../types/pet";
import { useHost } from "./host";
import { hasCore, isOrbit } from "./orbit/orbit";
import { StudioFrame } from "./StudioFrame";
import type { PreviewActions } from "./StudioPreview";

const percent = (value: number) => value * 100 + "%";
const place = ({ canvas, crop }: Figure) =>
  ({ aspectRatio: canvas.width + "/" + canvas.height, "--drawn-top": crop.y, "--drawn-height": crop.height }) as CSSProperties;
const Portrait = ({ figure: { src, crop } }: { figure: Figure }) => <img className="desk-portrait" src={src} alt="" draggable={false}
  style={{ left: percent(crop.x), top: percent(crop.y), width: percent(crop.width), height: percent(crop.height) }}/>;

// The same spot and size as the live figure, for moments when she cannot move yet.
export function StillFigure({ figure }: { figure: Figure }) {
  return <div className="live-figure" style={place(figure)}><Portrait figure={figure}/></div>;
}

// Her picture appears at once. A moment later the same pose starts to breathe,
// blink and follow the pointer. The live copy runs in the studio's isolated
// frame, so nothing here can move or restyle the pet on the desktop. If it
// cannot load, the picture simply stays. Loading a rig keeps the page busy, so
// it waits until the picture has faded in. While the console covers the pet,
// this copy also speaks for her.
export function LiveFigure({ base, model, figure, still, performer }: {
  base: string; model: Live2DModelInfo; figure: Figure; still: boolean; performer: MutableRefObject<PreviewActions | null>;
}) {
  const [ready, setReady] = useState("");
  const [settled, setSettled] = useState(false);
  const actions = useRef<PreviewActions>(null);
  const holder = useRef<HTMLDivElement>(null);
  const key = model.name + "\n" + model.url;
  const host = useHost();
  const reduced = useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);
  const alive = !still && !reduced && hasCore() && !isOrbit(model);
  const rig = useMemo<Outfit>(() => ({ ...model, label: "", expressions: model.expressions ?? [], motions: model.motionGroups ?? [] }), [key]);
  const models = useMemo(() => [rig], [rig]);

  useEffect(() => {
    if (!alive) return;
    const timer = window.setTimeout(() => setSettled(true), 450);
    return () => window.clearTimeout(timer);
  }, [alive]);
  useEffect(() => {
    if (!alive) return;
    let frame = 0, x = 0, y = 0;
    const aim = () => {
      frame = 0;
      const box = holder.current?.getBoundingClientRect();
      if (box) actions.current?.look?.(x - box.left, y - box.top);
    };
    const follow = (event: PointerEvent) => {
      x = event.clientX; y = event.clientY;
      if (!frame) frame = window.requestAnimationFrame(aim);
    };
    host.addEventListener("pointermove", follow);
    return () => { host.removeEventListener("pointermove", follow); window.cancelAnimationFrame(frame); };
  }, [alive, host]);
  useEffect(() => {
    if (ready !== key) return;
    const actor = actions.current;
    performer.current = actor;
    // From here on she rests, performs and moves her mouth like the pet does.
    actor?.quiet?.();
    return () => { if (performer.current === actor) performer.current = null; };
  }, [ready, key, performer]);

  return <div className="live-figure" ref={holder} data-live={ready === key || undefined} style={place(figure)}>
    <Portrait figure={figure}/>
    {alive && settled && <StudioFrame key={key} ref={actions} base={base} model={rig} models={models} frame="full"
      onReady={(_name, ok) => { if (ok) window.setTimeout(() => setReady(key), 60); }} onThumbnail={() => {}}/>}
  </div>;
}
