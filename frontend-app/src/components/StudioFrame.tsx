import { t } from "../i18n";
import React, { useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import type { PreviewActions, PreviewProps } from "./StudioPreview";
import { useFraming } from "./FramingPicker";
import { useHost } from "./host";
import type { Framing } from "../services/framing";
import type { Figure } from "../services/modelPortrait";

// Cubism Core retains typed views into its arena. Loading another rig can grow
// that arena and leave the desktop rendering the *old* vertices indefinitely.
// A separate document gives the preview its own Core, heap, textures and ticker.
export const StudioFrame = React.forwardRef<PreviewActions, Omit<PreviewProps, "thumbnails" | "framing"> & {
  frame?: Framing; onFigure?: (figure?: Figure) => void;
}>(function StudioFrame(
  { base, model, models, onReady, onThumbnail, onFigure, frame: fixed }, ref
) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [online, setOnline] = useState(false);
  const chosen = useFraming(model);
  const framing = fixed ?? chosen;
  const host = useHost();
  function send(message: object) {
    // file: documents have opaque origins. Only the child window receives this.
    frame.current?.contentWindow?.postMessage(message, "*");
  }
  useImperativeHandle(ref, () => ({
    expression: index => send({ type: "expression", index }),
    motion: group => send({ type: "motion", group }),
    look: (x, y) => send({ type: "look", x, y }),
    figure: () => send({ type: "figure" }),
    speak: (value, text, voiced) => send({ type: "speak", value, text, voiced }),
    lip: value => send({ type: "lip", value }),
    quiet: () => send({ type: "quiet" }),
    ponder: on => send({ type: "ponder", on }),
  }), []);

  useLayoutEffect(() => {
    function receive(event: MessageEvent) {
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const message = event.data;
      switch (message?.type) {
        case "studio-loaded": setOnline(true); break;
        case "ready": onReady(message.name, message.ready); break;
        case "thumbnail": onThumbnail(message.name, message.image); break;
        case "figure": onFigure?.(message.figure); break;
        case "escape":
          host.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true }));
          break;
      }
    }
    host.addEventListener("message", receive);
    return () => host.removeEventListener("message", receive);
  }, [onReady, onThumbnail, onFigure, host]);

  useEffect(() => {
    // Send outfit metadata only. Persona, credentials and conversations stay in the parent.
    if (online) send({ type: "load", base, model, models, framing });
  }, [online, base, model, models, framing]);

  return <div className="cs-pixi">
    <iframe ref={frame} title={t("立绘预览")} src="./index.html#studio-preview" tabIndex={-1} />
  </div>;
});
