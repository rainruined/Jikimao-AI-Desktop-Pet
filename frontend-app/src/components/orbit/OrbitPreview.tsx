import { t } from "../../i18n";
import React, { useImperativeHandle, useLayoutEffect, useRef } from "react";
import type { PreviewActions, PreviewProps } from "../StudioPreview";
import { animateCat, coreHint, isOrbit, type Cat } from "./orbit";
import "./orbit.css";

export const OrbitPreview = React.forwardRef<PreviewActions, PreviewProps>(function OrbitPreview(
  { model, onReady }, ref
) {
  const holder = useRef<HTMLDivElement>(null);
  const actor = useRef<Cat | null>(null);
  const report = useRef(onReady);
  report.current = onReady;
  const builtin = isOrbit(model);
  useImperativeHandle(ref, () => ({
    expression(index) { actor.current?.expression(index, true); },
    motion(name) { actor.current?.motion(name); },
  }), []);
  useLayoutEffect(() => {
    if (builtin && holder.current) actor.current = animateCat(holder.current, () => false);
    report.current(model.name, !!actor.current);
    return () => { actor.current?.dispose(); actor.current = null; };
  }, [model.name, builtin]);
  if (!builtin) return <div className="cs-preview-state" role="status">{t(coreHint)}</div>;
  return <div className="cs-pixi orbit-preview" ref={holder}
    onPointerMove={e => {
      const box = e.currentTarget.getBoundingClientRect();
      actor.current?.gaze((e.clientX - box.left) / box.width * 2 - 1, (e.clientY - box.top) / box.height * 2 - 1);
    }}
    onClick={e => {
      const zone = actor.current?.zoneAt(e.clientX, e.clientY);
      if (zone) actor.current?.touch(zone);
    }}
  ><canvas className="orbit-art" width={640} height={640} aria-label="jikimao"/></div>;
});
