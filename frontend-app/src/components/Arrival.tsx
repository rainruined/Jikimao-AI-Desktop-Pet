import { useEffect, useRef, useState } from "react";
import { roleDisplayName, t } from "../i18n";
import type { KnownRole } from "../services/companion";
import { StillFigure } from "./LiveFigure";
import { Sky } from "./StarDial";
import { useTheme } from "./useCompanion";
import type { Figure } from "../services/modelPortrait";

// Keeps the last value for a moment, so what is leaving can fade out.
function useLinger<T>(value: T | undefined, ms: number): { value: T; leaving: boolean } | undefined {
  const last = useRef<T>();
  if (value) last.current = value;
  const [gone, setGone] = useState(!value);
  const here = !!value;
  useEffect(() => {
    if (here) { setGone(false); return; }
    const timer = window.setTimeout(() => setGone(true), ms);
    return () => window.clearTimeout(timer);
  }, [here, ms]);
  if (value) return { value, leaving: false };
  return !gone && last.current ? { value: last.current, leaving: true } : undefined;
}

// A change of character needs no announcement. She already stands where the
// home page will show her, and a thin line runs until her side is connected.
export function Arrival({ role, currentId, currentFigure, chat }: {
  role?: KnownRole; currentId: string; currentFigure?: Figure; chat: boolean;
}) {
  const shown = useLinger(role, 300);
  const id = shown?.value.id ?? "";
  const { palette } = useTheme(id);
  // Before the switch completes the desktop still belongs to the previous role.
  const figure = id && id === currentId ? currentFigure : undefined;
  if (!shown) return null;
  const name = roleDisplayName(id, shown.value.name);
  return <div className="arrival scene" data-theme={palette} data-chat={chat || undefined} data-arrival={shown.leaving ? undefined : id} data-leaving={shown.leaving || undefined}
    role="status" aria-label={shown.leaving ? undefined : t("切换中…") + " " + name} key={id}>
    <Sky role={id}/>
    <div className="desk-figure">{figure ? <StillFigure figure={figure}/> :
      <div className="desk-initial" aria-hidden="true">{Array.from(name)[0] || "✦"}</div>}</div>
    <div className="desk-signature"><strong><bdi>{name}</bdi></strong><div><i className="arrival-line" aria-hidden="true"/></div></div>
  </div>;
}
