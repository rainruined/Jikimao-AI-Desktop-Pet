import React, { useEffect, useState } from "react";
import { t } from "../i18n";
import type { BootStatus } from "../types/pet";

interface BootSplashProps {
  status: BootStatus | null;
  connected: boolean;
  modelReady: boolean;
  onRetry: () => void;
  onQuit: () => void;
}

export const BootSplash: React.FC<BootSplashProps> = ({
  status,
  connected,
  modelReady,
  onRetry,
  onQuit,
}) => {
  const isError = status?.phase === "error";
  const allReady = (!status || status.phase === "ready") && connected && modelReady;
  const [mounted, setMounted] = useState(!allReady);
  const [fading, setFading] = useState(false);

  useEffect(() => {
    if (allReady) {
      setFading(true);
      const timer = window.setTimeout(() => setMounted(false), 340);
      return () => window.clearTimeout(timer);
    }
    setMounted(true);
    setFading(false);
    return undefined;
  }, [allReady]);

  if (!mounted) return null;

  const progress =
    status?.phase === "error"
      ? status.progress
      : status?.phase === "ready"
        ? connected
          ? 96
          : 90
        : Math.max(10, status?.progress ?? 18);

  return (
    <div className={`boot-splash ${fading ? "fade-out" : ""} ${isError ? "has-error" : ""}`}>
      <div className="boot-paw-wrap" aria-hidden="true">
        <svg className="boot-paw-svg" viewBox="0 0 112 112" width="76" height="76">
          <defs>
            {/* Fluffy lavender-violet paw fur */}
            <linearGradient id="pawFur" x1="15%" y1="0%" x2="85%" y2="100%">
              <stop offset="0%" stopColor="#c4b5fd" />
              <stop offset="50%" stopColor="#8b5cf6" />
              <stop offset="100%" stopColor="#6d28d9" />
            </linearGradient>
            {/* Squishy warm fleshy cat-paw pads (肉色肉球) */}
            <radialGradient id="beanGrad" cx="42%" cy="34%" r="68%">
              <stop offset="0%" stopColor="#fff3ec" />
              <stop offset="52%" stopColor="#ffc8b8" />
              <stop offset="100%" stopColor="#ee9b8b" />
            </radialGradient>
            <linearGradient id="furGlow" x1="0%" y1="0%" x2="0%" y2="100%">
              <stop offset="0%" stopColor="#ffffff" stopOpacity="0.35" />
              <stop offset="100%" stopColor="#ffffff" stopOpacity="0" />
            </linearGradient>
          </defs>

          {/* Twinkling four-point stars */}
          <path
            className="paw-star s1"
            d="M15 15 L17 20.5 L22.5 22.5 L17 24.5 L15 30 L13 24.5 L7.5 22.5 L13 20.5 Z"
            fill="#e9d5ff"
          />
          <path
            className="paw-star s2"
            d="M96 17 L97.6 21.4 L102 23 L97.6 24.6 L96 29 L94.4 24.6 L90 23 L94.4 21.4 Z"
            fill="#f5d0fe"
          />

          {/* Outer fluffy purple cat paw silhouette */}
          <g fill="url(#pawFur)" stroke="#ddd6fe" strokeOpacity="0.45" strokeWidth="1.6">
            <ellipse cx="26" cy="49" rx="13.5" ry="16" transform="rotate(-22 26 49)" />
            <ellipse cx="45" cy="34" rx="13.5" ry="17" transform="rotate(-7 45 34)" />
            <ellipse cx="67" cy="34" rx="13.5" ry="17" transform="rotate(7 67 34)" />
            <ellipse cx="86" cy="49" rx="13.5" ry="16" transform="rotate(22 86 49)" />
            <path d="M56 44 C34 44 21 60 24 78 C27 93 40 99 56 97 C72 99 85 93 88 78 C91 60 78 44 56 44 Z" />
          </g>

          {/* Subtle fur inner sheen */}
          <ellipse cx="56" cy="52" rx="22" ry="9" fill="url(#furGlow)" />

          {/* 4 Plump Toe-Bean Pads (小肉球) */}
          <g fill="url(#beanGrad)">
            <ellipse cx="27.5" cy="49.5" rx="7.6" ry="9.8" transform="rotate(-20 27.5 49.5)" />
            <ellipse cx="45.5" cy="35.5" rx="7.8" ry="10.4" transform="rotate(-6 45.5 35.5)" />
            <ellipse cx="66.5" cy="35.5" rx="7.8" ry="10.4" transform="rotate(6 66.5 35.5)" />
            <ellipse cx="84.5" cy="49.5" rx="7.6" ry="9.8" transform="rotate(20 84.5 49.5)" />
            {/* Big Plump Clover/Heart Palm Pad (大肉球) */}
            <path d="M56 54 C46 54 35 64 36 76 C37 85 45 88 52 85.5 C54.5 84.6 57.5 84.6 60 85.5 C67 88 75 85 76 76 C77 64 66 54 56 54 Z" />
          </g>

          {/* Glossy jelly highlights on every 肉球 */}
          <g fill="#ffffff" fillOpacity="0.68">
            <ellipse cx="25.5" cy="45.8" rx="2.3" ry="3.2" transform="rotate(-20 25.5 45.8)" />
            <ellipse cx="43.5" cy="31.5" rx="2.4" ry="3.4" transform="rotate(-6 43.5 31.5)" />
            <ellipse cx="64.5" cy="31.5" rx="2.4" ry="3.4" transform="rotate(6 64.5 31.5)" />
            <ellipse cx="82.5" cy="45.8" rx="2.3" ry="3.2" transform="rotate(20 82.5 45.8)" />
            <ellipse cx="49" cy="64" rx="5.5" ry="3.2" transform="rotate(-14 49 64)" />
            <circle cx="62" cy="63" r="2.1" fillOpacity="0.45" />
          </g>
        </svg>
      </div>

      <div className="boot-title">
        <span>{t("正在启动")}</span>
        <span className="boot-dots">
          <i>.</i>
          <i>.</i>
          <i>.</i>
        </span>
      </div>

      {isError && <div className="boot-sub err" role="alert">{status?.text || t("启动遇到一点问题")}</div>}

      <div className="boot-progress-track">
        <div className="boot-progress-fill" style={{ width: `${progress}%` }} />
      </div>

      {isError && (
        <div className="boot-err-actions">
          <button className="primary-btn" onClick={onRetry}>
            {t("重试启动")}
          </button>
          <button className="ghost-btn" onClick={onQuit}>
            {t("退出")}
          </button>
        </div>
      )}
    </div>
  );
};
