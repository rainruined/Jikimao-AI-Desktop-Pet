import { useEffect, useRef, type ReactNode } from "react";
import { ArrowUp, Square } from "lucide-react";
import { t } from "../i18n";
import type { ChatState } from "../services/companion";
import { useDraft } from "./useDraft";
import "./Chat.css";

type Props = {
  name: string;
  drafts: Map<string, string>;
  draftKey: string;
  connected: boolean;
  busy: boolean;
  chatState: ChatState;
  samples: boolean;
  tools: ReactNode;
  onSend: (text: string) => Promise<boolean>;
  onInterrupt: () => void;
};

export function Composer({ name, drafts, draftKey, connected, busy, chatState, samples, tools, onSend, onInterrupt }: Props) {
  const { value, edit, error, submit } = useDraft(true, drafts, draftKey);
  const field = useRef<HTMLTextAreaElement>(null);
  const composing = useRef(false);
  const offline = samples && (chatState === "missing" || chatState === "paused" || chatState === "invalid");
  useEffect(() => { field.current?.focus({ preventScroll: true }); }, []);
  const send = () => { if (connected) void submit(onSend); };
  const sample = (text: string) => { edit(t(text)); field.current?.focus(); };
  return <form className="composer" onSubmit={e => { e.preventDefault(); send(); }}
    onClick={e => { if (e.target === e.currentTarget) field.current?.focus(); }}>
    <textarea ref={field} data-chat-input rows={1} value={value} maxLength={4000}
      aria-label={t("输入聊天内容")} placeholder={t("给 {0} 发消息…", name)}
      onChange={e => edit(e.target.value)}
      onCompositionStart={() => { composing.current = true; }}
      onCompositionEnd={() => { composing.current = false; }}
      onKeyDown={e => {
        // Chromium can end composition before the last keydown of an IME
        // candidate. That key confirms a word and must not send the message.
        if (e.key !== "Enter" || e.shiftKey || composing.current || e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229) return;
        e.preventDefault();
        send();
      }}/>
    {error && <p className="composer-issue" role="alert">{t("没发出去，草稿还在。请再试一次。")}</p>}
    {offline && !value.trim() && <div className="composer-samples">
      {chatState === "missing" && <button type="button" data-sample-hello onClick={() => sample("你好！")}>{t("打个招呼")}</button>}
      <button type="button" data-sample-time onClick={() => sample("现在几点了？")}>{t("试试问时间")}</button>
    </div>}
    <footer>
      {tools}
      {busy && !value.trim() ?
        <button type="button" className="composer-send" data-chat-stop onClick={onInterrupt} title={t("打断")} aria-label={t("打断")}><Square size={13} fill="currentColor"/></button> :
        <button type="submit" className="composer-send" data-chat-send disabled={!connected || !value.trim()}
          title={t("发送")} aria-label={t("发送")}><ArrowUp size={18}/></button>}
    </footer>
  </form>;
}
