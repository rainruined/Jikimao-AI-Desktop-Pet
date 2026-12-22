import React from "react";
import { t } from "../i18n";
import {
  Eye,
  EyeOff,
  MessageSquare,
  Mic,
  MicOff,
  Monitor,
  MonitorOff,
  SlidersHorizontal,
  Square,
} from "lucide-react";

interface FloatingPillProps {
  connected: boolean;
  watching: boolean;
  micOn: boolean;
  peekOn: boolean;
  inputOpen: boolean;
  isBusy: boolean;
  onToggleInput: () => void;
  onToggleWatch: () => void;
  onToggleMic: () => void;
  onTogglePeek: () => void;
  onInterrupt: () => void;
  onOpenPanel: () => void;
}

export const FloatingPill: React.FC<FloatingPillProps> = ({
  connected,
  watching,
  micOn,
  peekOn,
  inputOpen,
  isBusy,
  onToggleInput,
  onToggleWatch,
  onToggleMic,
  onTogglePeek,
  onInterrupt,
  onOpenPanel,
}) => {
  return (
    <div
      className={`floating-pill ${watching ? "watching" : ""} ${!connected ? "disconnected" : ""}`}
      onMouseEnter={() => window.petApi?.updateComponentHover("floating-pill", true)}
      onMouseLeave={() => window.petApi?.updateComponentHover("floating-pill", false)}
    >
      <div className="pill-summary">
        <span className={`status-dot ${connected ? "online" : "offline"}`} />
        {!connected ? <span>{t("重连中")}</span> : watching ? <span>{t("👀 观看屏幕中")}</span> : micOn ? <Mic size={13}/> : <MicOff size={13}/>}
      </div>

      <div className="pill-actions">
        <button
          className={`pill-btn ${inputOpen ? "active" : ""}`}
          onClick={onToggleInput}
          title={inputOpen ? t("收起打字框") : t("展开打字框")}
          aria-expanded={inputOpen}
        >
          <MessageSquare size={13} />
          <span>{t("打字")}</span>
        </button>

        <button
          className={`pill-btn ${watching ? "active" : ""}`}
          onClick={onToggleWatch}
          title={watching ? t("停止观看屏幕") : t("开始观看屏幕")}
          aria-pressed={watching}
        >
          {watching ? <MonitorOff size={13} /> : <Monitor size={13} />}
          <span>{watching ? t("停看") : t("看屏")}</span>
        </button>

        <button
          className={`pill-btn ${micOn ? "active" : "muted"}`}
          onClick={onToggleMic}
          title={micOn ? t("关闭麦克风") : t("开启麦克风")}
          aria-pressed={micOn}
        >
          {micOn ? <Mic size={13} /> : <MicOff size={13} />}
          <span>{micOn ? t("麦开") : t("麦关")}</span>
        </button>

        <button
          className={`pill-btn ${peekOn ? "active" : ""}`}
          onClick={onTogglePeek}
          title={t("空闲时约每 15～25 分钟将前台窗口截图发给模型，点击切换")}
          aria-pressed={peekOn}
        >
          {peekOn ? <Eye size={13} /> : <EyeOff size={13} />}
          <span>{peekOn ? t("偷看") : t("闭眼")}</span>
        </button>

        {isBusy && (
          <button className="pill-btn stop" onClick={onInterrupt} title={t("打断当前说话")}>
            <Square size={12} />
            <span>{t("打断")}</span>
          </button>
        )}

        <button className="pill-btn" onClick={onOpenPanel} title={t("打开控制台")}>
          <SlidersHorizontal size={13} />
        </button>
      </div>
    </div>
  );
};
