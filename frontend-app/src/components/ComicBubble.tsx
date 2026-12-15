import { onViewport, viewport, workArea } from "../services/petViewport";
import { bubbleWidth, placeBubble } from "../services/bubbleLayout";
import React, { useLayoutEffect, useRef, useState } from "react";
import type { ToolNotice } from "../services/toolFeedback";
import type { HeadRect } from "../types/pet";
import { t } from "../i18n";
import { localizeNotice } from "../services/localizeNotice";

interface ComicBubbleProps {
  visible: boolean;
  thinking: boolean;
  notice?: ToolNotice | null;
  scrollable?: boolean;
  text: string;
  imageUrl: string | null;
  headRect: HeadRect | null;
  onClose: () => void;
  onZoomImage: (url: string) => void;
}

export const ComicBubble: React.FC<ComicBubbleProps> = ({
  visible,
  thinking,
  notice,
  scrollable = false,
  text,
  imageUrl,
  headRect,
  onClose,
  onZoomImage,
}) => {
  const boxRef = useRef<HTMLDivElement | null>(null);
  const [imageLoaded, setImageLoaded] = useState("");
  const [pos, setPos] = useState({ left: 120, top: 120 });

  const parts = text
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  const topLine = parts[0] || "";
  const subLine = parts.slice(1).join(" ");

  useLayoutEffect(() => {
    if (!visible || !boxRef.current) {
      window.petApi?.updateBubbleRect?.(null);
      return;
    }
    const box = boxRef.current;
    const reposition = () => {
      const { width: vw, height: vh } = workArea();
      box.style.maxWidth = bubbleWidth(vw, headRect) + "px";
      const { left, top } = placeBubble(vw, vh, headRect, box.offsetWidth, box.offsetHeight);
      const frame = viewport();
      const next = { left: left - (frame?.left ?? 0), top: top - (frame?.top ?? 0) };
      window.petApi?.updateBubbleRect?.({ left, top, right: left + box.offsetWidth, bottom: top + box.offsetHeight });
      setPos(prev => prev.left === next.left && prev.top === next.top ? prev : next);
    };
    reposition();
    const offViewport = onViewport(reposition);
    const observer = new ResizeObserver(reposition);
    observer.observe(box);
    window.addEventListener("resize", reposition);
    return () => {
      offViewport();
      observer.disconnect();
      window.removeEventListener("resize", reposition);
    };
  }, [visible, thinking, text, imageUrl, imageLoaded, notice, headRect]);

  const hasInteractiveImg = Boolean(imageUrl);
  const interactive = hasInteractiveImg || scrollable;
  useLayoutEffect(() => {
    // Replacing an image with plain dialogue need not fire mouseleave.
    if (!visible || !interactive) window.petApi?.updateComponentHover("comic-bubble", false);
    return () => { window.petApi?.updateComponentHover("comic-bubble", false); };
  }, [visible, interactive]);

  return (
    <div
      ref={boxRef}
      className={`comic-bubble ${visible ? "show" : ""} ${thinking ? "thinking" : ""} ${hasInteractiveImg ? "has-img" : ""}`}
      style={{ left: pos.left, top: pos.top }}
      onMouseEnter={() => {
        if (interactive) window.petApi?.updateComponentHover("comic-bubble", true);
      }}
      onMouseLeave={() => {
        if (interactive) window.petApi?.updateComponentHover("comic-bubble", false);
      }}
    >
      {interactive && !thinking && (
          <button
            className="comic-close"
            title={t("关闭")}
            onClick={(e) => {
              e.stopPropagation();
              window.petApi?.updateComponentHover("comic-bubble", false);
              onClose();
            }}
          >
            ×
          </button>
      )}
      {hasInteractiveImg && (
          <img
            className="comic-pic"
            src={imageUrl!}
            alt={t("图片未能载入，请到图廊查看")}
            onLoad={() => setImageLoaded(imageUrl!)}
            onError={() => setImageLoaded("")}
            title={t("点击查看大图")}
            onClick={() => onZoomImage(imageUrl!)}
          />
      )}

      {notice && (
        <div className={`comic-notice ${notice.status}`} role="status">
          {localizeNotice(notice.text)}
        </div>
      )}
      {thinking && !topLine ? (
        <div className="thinking-dots">
          <span />
          <span />
          <span />
        </div>
      ) : scrollable ? (
        <div className="comic-main comic-scroll" lang={/[\u3040-\u30ff]/.test(text) ? "ja" : "zh-CN"}>
          {text}
        </div>
      ) : (
        <>
          {topLine && (
            <div
              lang={/[\u3040-\u30ff]/.test(topLine) ? "ja" : "zh-CN"}
              className={`comic-main ${/[\u3040-\u30ff]/.test(topLine) ? "is-ja" : ""}`}
            >
              {topLine}
            </div>
          )}
          {subLine && (
            <div lang="zh-CN" className="comic-sub">
              {subLine}
            </div>
          )}
        </>
      )}
    </div>
  );
};
