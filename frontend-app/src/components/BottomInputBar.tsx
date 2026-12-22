import React, { useEffect, useRef } from "react";
import { PanelRightOpen, Send, Square, X } from "lucide-react";
import { roleDisplayName, t } from "../i18n";
import type { ChatState } from "../services/companion";
import { useDraft } from "./useDraft";
import "./FloatingControls.css";

interface BottomInputBarProps {
  open: boolean;
  isBusy: boolean;
  lockWhileBusy?: boolean;
  maxLength?: number;
  onSendText: (text: string, viaEnter: boolean) => void | boolean | Promise<boolean>;
  connected?: boolean;
  roleId?: string;
  roleName?: string;
  draftKey?: string;
  drafts?: Map<string, string>;
  chatState?: ChatState;
  onConnect?: () => void;
  onExpand?: () => void;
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
  connected = true, roleId, roleName, draftKey, drafts, chatState, onConnect, onExpand,
}) => {
  // The parent keys this component by backend + role.
  const { value, edit, error, submit: sendDraft } = useDraft(open, drafts, draftKey);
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
    if (connected && !(isBusy && lockWhileBusy)) void sendDraft(message => onSendText(message, viaEnter));
  };
  const offline = chatState === "missing" || chatState === "paused" || chatState === "invalid";

  return (
    <div
      className="quick-input-bar"
      onMouseEnter={() => window.petApi?.updateComponentHover("input-bar", true)}
      onMouseLeave={() => window.petApi?.updateComponentHover("input-bar", false)}
    >
      {(!connected || error || offline) && <div className="bar-options" role="status">
        {!connected ? <span>{t("正在重新连接，草稿会保留。")}</span> :
          error ? <span>{t("没发出去，草稿还在。请再试一次。")}</span> :
          <>
            {!value.trim() ? <>
              {chatState === "missing" && <button type="button" data-sample-hello onClick={() => {
                edit(t("你好！"));
                inputRef.current?.focus();
              }}>{t("打个招呼")}</button>}
              <button type="button" data-sample-time onClick={() => {
                edit(t("现在几点了？"));
                inputRef.current?.focus();
              }}>{t("试试问时间")}</button>
            </> : <span>{t("本机体验")}</span>}
            {onConnect && <button type="button" data-input-connect onClick={onConnect}>
              {t(chatState === "paused" ? "重新确认代理" : "连接聊天模型")}
            </button>}
          </>}
      </div>}
      <input
        ref={inputRef}
        className="bar-input"
        type="text"
        maxLength={maxLength}
        aria-label={t("输入聊天内容")}
        placeholder={roleName ? t("给 {0} 发消息…", roleDisplayName(roleId, roleName)) : t("跟她说点什么…（回车发送，Esc 收起）")}
        value={value.replace(/\s*\n\s*/g, " ")}
        onChange={(e) => edit(e.target.value)}
        onCompositionStart={() => {
          composingRef.current = true;
        }}
        onCompositionEnd={() => {
          composingRef.current = false;
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape" && !composingRef.current && !e.nativeEvent.isComposing) {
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
        <button className="bar-icon-btn send" disabled={!connected || !value.trim()} onClick={() => submit(false)}
          aria-label={t("发送")} title={t("发送")}>
          <Send size={13} />
        </button>
      )}

      {onExpand && <button className="bar-icon-btn" data-bar-expand onClick={onExpand} title={t("在控制台中打开")} aria-label={t("在控制台中打开")}>
        <PanelRightOpen size={14} />
      </button>}
      <button className="bar-icon-btn" onClick={onClose} title={t("收起打字框")}>
        <X size={13} />
      </button>
    </div>
  );
};
