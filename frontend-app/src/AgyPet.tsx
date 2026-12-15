import React, { useCallback, useEffect, useRef, useState } from "react";
import { MessageSquare, Square } from "lucide-react";
import { BottomInputBar } from "./components/BottomInputBar";
import { ComicBubble } from "./components/ComicBubble";
import { Live2DStage, type Live2DStageHandle } from "./components/Live2DStage";
import type { HeadRect, Live2DModelInfo } from "./types/pet";
import { t } from "./i18n";

const OPENING = "你是我的桌宠极其猫（Gemini Chan）。请用轻松、简短的中文陪我聊天。";
const emotions: Record<string, number> = {
  neutral: 0, joy: 4, smirk: 2, anger: 10, sadness: 8,
  surprise: 3, disgust: 9, fear: 7, sleepy: 5, star: 6,
};

// Only local expression indexes. Never interpret response text as HTML, URLs or commands.
function expression(text: string) {
  const tag = /^\s*\[([a-z]+)\]/i.exec(text)?.[1].toLowerCase();
  if (tag && Object.hasOwn(emotions, tag)) return emotions[tag];
  if (/晚安|困了|おやすみ|😴/.test(text)) return emotions.sleepy;
  if (/难过|抱抱|难受|😭/.test(text)) return emotions.sadness;
  if (/太棒|厉害|✨/.test(text)) return emotions.star;
  if (/惊讶|居然|😮|！？/.test(text)) return emotions.surprise;
  if (/哈哈|开心|😊|！/.test(text)) return emotions.joy;
  return emotions.smirk;
}

export function AgyPet() {
  const api = window.petApi!;
  const stage = useRef<Live2DStageHandle>(null);
  const [model, setModel] = useState<Live2DModelInfo | null>(null);
  const [modelFailed, setModelFailed] = useState(false);
  const [headRect, setHeadRect] = useState<HeadRect | null>(null);
  const [inputOpen, setInputOpen] = useState(false);
  const [opening, setOpening] = useState<string | null>(OPENING);
  const [visible, setVisible] = useState(false);
  // Translate only our own notices. A reply can match a label word for word.
  const [reply, setReply] = useState<string | { notice: string }>("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef(false);
  const cancelling = useRef(false);
  const response = useRef("");
  const relaxTimer = useRef<number>();

  const relax = () => {
    window.clearTimeout(relaxTimer.current);
    relaxTimer.current = window.setTimeout(() => stage.current?.setExpression(0), 3500);
  };

  const cancel = useCallback(() => {
    if (!pending.current || cancelling.current) return;
    cancelling.current = true;
    setStatus("正在停止…");
    void api.agyCancel().catch(() => {
      cancelling.current = false;
      if (pending.current) setStatus("停止失败，请重试");
    });
  }, [api]);

  useEffect(() => {
    let active = true;
    void api.getAgyModelRoot().then((url) => {
      if (!active) return;
      if (!/^jkm-model:\/\/local\/[^/?#]+\.model3\.json$/i.test(url)) {
        setModelFailed(true);
        return;
      }
      setModel({ name: "jikimao", url, kScale: 0.23, emotionMap: emotions });
    }).catch(() => { if (active) setModelFailed(true); });

    const offText = api.onAgyText((delta) => {
      if (!pending.current || cancelling.current || !delta) return;
      response.current += delta;
      setReply(response.current);
    });
    const offStatus = api.onAgyStatus((value) => {
      if (pending.current && !cancelling.current) setStatus(value);
    });
    const offAction = api.onPetAction?.((action) => {
      if (action === "toggle-input") setInputOpen((open) => !open);
      if (action === "reset-pos") stage.current?.resetPosition();
      if (action === "agy-cancel") cancel();
    });
    return () => {
      active = false;
      offText();
      offStatus();
      offAction?.();
      window.clearTimeout(relaxTimer.current);
    };
  }, [api, cancel]);

  useEffect(() => {
    api.setOverlayOpen(inputOpen);
    const clear = () => {
      if (!inputOpen && !stage.current?.isDragging()) api.clearHover();
    };
    window.addEventListener("blur", clear);
    document.addEventListener("mouseleave", clear);
    return () => {
      window.removeEventListener("blur", clear);
      document.removeEventListener("mouseleave", clear);
    };
  }, [api, inputOpen]);

  async function send(text: string) {
    if (!text.trim() || pending.current) return;
    pending.current = true;
    cancelling.current = false;
    response.current = "";
    setBusy(true);
    setVisible(true);
    setReply("");
    setStatus("正在发送…");
    const prefix = opening?.trim();
    setOpening(null);
    try {
      const result = await api.agySend(prefix ? prefix + "\n" + text : text);
      if (result.cancelled) {
        setReply(response.current || { notice: "已停止本轮对话。" });
      } else if (!result.ok) {
        setVisible(true);
        setReply(result.error || { notice: "Antigravity 未完成本轮对话。" });
      } else if (!response.current.trim()) {
        setReply({ notice: "本轮没有文字回复。" });
      } else {
        stage.current?.setExpression(expression(response.current));
        relax();
      }
    } catch {
      setVisible(true);
      setReply({ notice: "无法连接桌宠的 Antigravity 会话，请检查本机 agy CLI。" });
    } finally {
      pending.current = false;
      setBusy(false);
      setStatus("");
    }
  }

  const activity = t(status || "手动聊天");
  const message = typeof reply === "string" ? reply : t(reply.notice);
  const summary = "Antigravity · AGY / ACP · " + activity + (modelFailed ? " · " + t("立绘加载失败") : "");
  return (
    <div className="pet-root agy-pet">
      <Live2DStage
        ref={stage}
        modelInfo={model}
        isBusy={() => pending.current}
        onTapPart={relax}
        onHeadRectChange={setHeadRect}
        onModelError={() => setModelFailed(true)}
        onContextMenu={() => api.showPetContextMenu?.({
          inputOpen, watching: false, micOn: false, peekOn: false, showPill: true,
        })}
      />
      <ComicBubble
        visible={visible}
        thinking={busy && !message.trim()}
        scrollable
        text={message}
        imageUrl={null}
        headRect={headRect}
        onClose={() => setVisible(false)}
        onZoomImage={() => {}}
      />
      <div
        className="floating-pill agy-pill"
        onMouseEnter={() => api.updateComponentHover("floating-pill", true)}
        onMouseLeave={() => api.updateComponentHover("floating-pill", false)}
      >
        <span role="status" title={summary}>
          {summary}
        </span>
        <button className="pill-btn" onClick={() => setInputOpen(!inputOpen)} aria-expanded={inputOpen}>
          <MessageSquare size={13} /> {inputOpen ? t("收起") : t("打字")}
        </button>
        {busy && (
          <button className="pill-btn stop" onClick={cancel}><Square size={12} /> {t("停止")}</button>
        )}
      </div>

      {inputOpen && <div className="overlay-click-catch" onClick={() => setInputOpen(false)} />}
      {inputOpen && opening !== null && (
        <label className="agy-opening">
          {t("首次发送时附上以下开场白，可编辑或清空")}
          <textarea
            rows={3}
            maxLength={256}
            value={opening}
            onChange={(e) => setOpening(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape") setInputOpen(false); }}
          />
        </label>
      )}
      <BottomInputBar
        open={inputOpen}
        isBusy={busy}
        lockWhileBusy
        maxLength={opening === null ? 32768 : 32768 - 257}
        onSendText={(text) => void send(text)}
        onInterrupt={cancel}
        onClose={() => setInputOpen(false)}
      />
    </div>
  );
}
