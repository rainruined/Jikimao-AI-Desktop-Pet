import React, { useEffect, useState } from "react";
import { roleDisplayName, t } from "../i18n";
import type { KnownRole } from "../services/companion";
import type { Figure } from "../services/modelPortrait";
import type { BootStatus } from "../types/pet";
import { StarDial } from "./StarDial";
import { useFigure } from "./useCompanion";
import "./BootSplash.css";

interface BootSplashProps {
  role: KnownRole;
  outfit?: string;
  status: BootStatus | null;
  connected: boolean;
  modelReady: boolean;
  onRetry: () => void;
  onQuit: () => void;
}

// One cat's paw in a single colour: four toes and a pad, nothing else.
const Paw = (props: React.SVGProps<SVGSVGElement>) => <svg viewBox="0 0 64 64" fill="currentColor" aria-hidden="true" {...props}>
  <ellipse cx="12.6" cy="29.4" rx="5.7" ry="7.7" transform="rotate(-26 12.6 29.4)"/>
  <ellipse cx="24.4" cy="17.2" rx="6.1" ry="8.6" transform="rotate(-9 24.4 17.2)"/>
  <ellipse cx="39.6" cy="17.2" rx="6.1" ry="8.6" transform="rotate(9 39.6 17.2)"/>
  <ellipse cx="51.4" cy="29.4" rx="5.7" ry="7.7" transform="rotate(26 51.4 29.4)"/>
  <path d="M32 30.4c-7.5 0-15.6 7.9-15.6 16.2 0 5.5 3.8 8.6 8.2 8.6 3 0 4.7-1.5 7.4-1.5s4.4 1.5 7.4 1.5c4.4 0 8.2-3.1 8.2-8.6 0-8.3-8.1-16.2-15.6-16.2Z"/>
</svg>;

const steps = 6;
// Head and shoulders above the edge of the card, whatever her proportions are.
function peek({ canvas, crop }: Figure) {
  const width = crop.width * canvas.width, height = crop.height * canvas.height;
  const tall = 184 / Math.max(.4, Math.min(.76, .4 + (1.9 - height / width) * .6));
  const wide = tall * width / height;
  return { height: tall, width: wide, left: 80 - wide / 2, top: 0 };
}

export const BootSplash: React.FC<BootSplashProps> = ({ role, outfit, status, connected, modelReady, onRetry, onQuit }) => {
  const isError = status?.phase === "error";
  const allReady = (!status || status.phase === "ready") && connected && modelReady;
  const [mounted, setMounted] = useState(!allReady);
  const [fading, setFading] = useState(false);
  const [slow, setSlow] = useState(false);
  const figure = useFigure(role.id, outfit);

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
  useEffect(() => {
    if (!mounted || allReady) { setSlow(false); return; }
    const timer = window.setTimeout(() => setSlow(true), 20000);
    return () => window.clearTimeout(timer);
  }, [mounted, allReady]);

  if (!mounted) return null;
  if (isError) return <div className="boot-splash has-error">
    <h2>{t("没能启动")}</h2>
    <div className="boot-sub err" role="alert">{status?.text || t("启动遇到一点问题")}</div>
    <div className="boot-err-actions">
      <button className="ghost-btn" onClick={onQuit}>{t("退出")}</button>
      <button className="primary-btn" onClick={onRetry}>{t("重试启动")}</button>
    </div>
  </div>;

  const progress = allReady ? 100 : status?.phase === "ready" ? connected ? 90 : 76 : Math.min(70, (status?.progress ?? 18) * .72);
  const done = allReady ? steps : Math.max(1, Math.floor(progress / 100 * steps));
  return <div className={"boot-splash" + (fading ? " fade-out" : "")} role="progressbar" aria-label={t("正在启动")}
    aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(progress)}>
    <div className="boot-card"><StarDial role={role.id || "jikimao_001"} clock={false}/></div>
    {figure ? <div className="boot-she"><img src={figure.src} alt="" draggable={false} style={peek(figure)}/></div> :
      <div className="boot-mark"><Paw/></div>}
    <div className="boot-words">
      <strong><bdi>{roleDisplayName(role.id, role.name) || t("极其猫")}</bdi></strong>
      <div className="boot-walk" aria-hidden="true">
        {Array.from({ length: steps }, (_, i) => <Paw key={i} data-done={i < done || undefined} data-next={i === done || undefined}/>)}
      </div>
      {slow && <p className="boot-slow">{t("启动比平时慢，请稍等。")}</p>}
    </div>
  </div>;
};
