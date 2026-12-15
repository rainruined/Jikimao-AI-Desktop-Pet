import React, { useEffect, useRef, useState } from "react";
import { Send, Square, X } from "lucide-react";
import { t } from "../i18n";
import "./FloatingControls.css";

interface BottomInputBarProps {
  open: boolean;
  isBusy: boolean;
  lockWhileBusy?: boolean;
  maxLength?: number;
  onSendText: (text: string, viaEnter: boolean) => void;
  onInterrupt: () => void;
  onClose: () => void;
}

export const BottomInputBar: React.FC<BottomInputBarProps> = ({
  open,
  isBusy,
  lockWhileBusy,
  maxLength,
  onSendText,
  onInterrupt,
  onClose,
}) => {
  const [value, setValue] = useState("");
  const composingRef = useRef(false);
  const inputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) {
      window.petApi?.updateComponentHover("input-bar", false);
      return;
    }
    const timer = window.setTimeout(() => inputRef.current?.focus(), 60);
    return () => {
      window.clearTimeout(timer);
      window.petApi?.updateComponentHover("input-bar", false);
    };
  }, [open]);

  if (!open) return null;

  const submit = (viaEnter: boolean) => {
    const message = value.trim();
    if (!message || (isBusy && lockWhileBusy)) return;
    setValue("");
    onSendText(message, viaEnter);
  };

  return (
    <div
      className="quick-input-bar"
      onMouseEnter={() => window.petApi?.updateComponentHover("input-bar", true)}
      onMouseLeave={() => window.petApi?.updateComponentHover("input-bar", false)}
    >
      <input
        ref={inputRef}
        className="bar-input"
        type="text"
        maxLength={maxLength}
        aria-label={t("输入聊天内容")}
        placeholder={t("跟她说点什么…（回车发送，Esc 收起）")}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onCompositionStart={() => {
          composingRef.current = true;
        }}
        onCompositionEnd={() => {
          composingRef.current = false;
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape") {
            e.preventDefault();
            onClose();
            return;
          }
          // Chromium can end composition before dispatching the final
          // keydown for the IME candidate. Never send that confirmation.
          if (e.key === "Enter" && !composingRef.current &&
              !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) {
            e.preventDefault();
            submit(true);
          }
        }}
      />

      {isBusy ? (
        <button className="bar-icon-btn stop" onClick={onInterrupt} title={t("打断")}>
          <Square size={12} />
        </button>
      ) : (
        <button className="bar-icon-btn send" onClick={() => submit(false)} title={t("发送")}>
          <Send size={13} />
        </button>
      )}

      <button className="bar-icon-btn" onClick={onClose} title={t("收起打字框")}>
        <X size={13} />
      </button>
    </div>
  );
};
