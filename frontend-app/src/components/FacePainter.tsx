import { useCallback, useEffect, useRef, useState } from "react";
import { avatarFor, hasFigure, rememberFigure } from "../services/avatars";
import { studioRequest, type Catalog, type Outfit } from "../services/studio";
import { hasCore, isOrbit, orbitFigure } from "./orbit/orbit";
import { StudioFrame } from "./StudioFrame";
import type { PreviewActions } from "./StudioPreview";

// A rig that cannot be drawn keeps its initial until the next launch.
const failed = new Set<string>();
const patience = 20_000;

// Someone who has never been on this desktop has no picture yet. When the
// switcher opens, draw each of them once from her own rig. It runs in the
// studio's isolated frame and never touches the pet or the character who is
// here. The catalogue also holds personas, so it is not read before then.
export function FacePainter({ base, ids }: { base: string; ids: string }) {
  const [queue, setQueue] = useState<{ id: string; model: Outfit }[]>([]);
  const frame = useRef<PreviewActions>(null);
  const next = queue[0];
  const done = useCallback((id: string, drawn = false) => {
    if (!drawn) failed.add(id);
    setQueue(rest => rest[0]?.id === id ? rest.slice(1) : rest);
  }, []);

  useEffect(() => {
    if (!ids || !hasCore()) return;
    let open = true;
    const timer = window.setTimeout(() => {
      const strangers = ids.split("\n").filter(id => !(avatarFor(id) && hasFigure(id)) && !failed.has(id));
      if (!strangers.length) return;
      studioRequest<Catalog>(base).then(({ roles, models }) => {
        if (!open) return;
        setQueue(strangers.flatMap(id => {
          const model = models.find(item => item.name === roles.find(role => role.id === id)?.selected);
          if (model && !isOrbit(model)) return [{ id, model }];
          if (model) void rememberFigure(id, orbitFigure, model.name).catch(() => {});
          else failed.add(id);
          return [];
        }));
      }).catch(() => { /* Initials are enough. */ });
    }, 280);
    return () => { open = false; window.clearTimeout(timer); setQueue([]); };
  }, [base, ids]);

  useEffect(() => {
    if (!next) return;
    const timer = window.setTimeout(() => done(next.id), patience);
    return () => window.clearTimeout(timer);
  }, [next, done]);

  return next ? <div className="face-painter" aria-hidden="true" data-painting={next.id}>
    <StudioFrame key={next.id} ref={frame} base={base} model={next.model} models={[next.model]} frame="full" onThumbnail={() => {}}
      onReady={(_name, ok) => {
        // Let hair and cloth settle for a moment before the picture is taken.
        if (ok) window.setTimeout(() => frame.current?.figure?.(), 260);
        else done(next.id);
      }}
      onFigure={figure => {
        if (!figure?.src.startsWith("data:image/png;base64,")) { done(next.id); return; }
        rememberFigure(next.id, figure, next.model.name).then(() => done(next.id, true), () => done(next.id));
      }}/>
  </div> : null;
}
