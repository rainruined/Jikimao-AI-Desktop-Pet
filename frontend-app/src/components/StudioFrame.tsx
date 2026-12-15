import { t } from "../i18n";
import React, { useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import type { PreviewActions, PreviewProps } from "./StudioPreview";

// Cubism Core retains typed views into its arena. Loading another rig can grow
// that arena and leave the desktop rendering the *old* vertices indefinitely.
// A separate document gives the preview its own Core, heap, textures and ticker.
export const StudioFrame = React.forwardRef<PreviewActions, Omit<PreviewProps, "thumbnails">>(function StudioFrame(
  { base, model, models, onReady, onThumbnail }, ref
) {
  const frame = useRef<HTMLIFrameElement>(null);
  const [online, setOnline] = useState(false);
  function send(message: object) {
    // file: documents have opaque origins. Only the child window receives this.
    frame.current?.contentWindow?.postMessage(message, "*");
  }
  useImperativeHandle(ref, () => ({
    expression: index => send({ type: "expression", index }),
    motion: group => send({ type: "motion", group }),
  }), []);

  useLayoutEffect(() => {
    function receive(event: MessageEvent) {
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const message = event.data;
      switch (message?.type) {
        case "studio-loaded": setOnline(true); break;
        case "ready": onReady(message.name, message.ready); break;
        case "thumbnail": onThumbnail(message.name, message.image); break;
        case "escape":
          window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", cancelable: true }));
          break;
      }
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [onReady, onThumbnail]);

  useEffect(() => {
    // Send outfit metadata only. Persona, credentials and conversations stay in the parent.
    if (online) send({ type: "load", base, model, models });
  }, [online, base, model, models]);

  return <div className="cs-pixi">
    <iframe ref={frame} title={t("立绘预览")} src="./index.html#studio-preview" tabIndex={-1} />
  </div>;
});
