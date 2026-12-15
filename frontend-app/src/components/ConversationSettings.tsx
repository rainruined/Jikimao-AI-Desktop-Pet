import { useEffect, useRef, useState } from "react";
import { Languages } from "lucide-react";
import { t, uiLanguages, isLanguage, type UiLanguage } from "../i18n";
import { resolveBackendUrl } from "../services/config";

type ReplyLanguage = UiLanguage | "default";

export function ConversationSettings({ base }: { base: string }) {
  const url = resolveBackendUrl(base, "/api/jkm/conversation-language");
  const [selected, setSelected] = useState<ReplyLanguage>();
  const [state, setState] = useState<"loading" | "pending" | "ready" | "saved" | "error">("loading");
  const request = useRef<AbortController>();

  async function sync(next?: ReplyLanguage) {
    request.current?.abort();
    const abort = new AbortController();
    request.current = abort;
    setState(next ? "pending" : "loading");
    const timer = window.setTimeout(() => abort.abort(), 8000);
    try {
      const response = await fetch(url, {
        redirect: "error", signal: abort.signal, cache: "no-store",
        ...(next && { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language: next }) }),
      });
      if (!response.ok) throw new Error();
      const { language } = await response.json();
      if (language !== "default" && !isLanguage(language)) throw new Error();
      if (request.current !== abort) return;
      setSelected(language);
      setState(next ? "saved" : "ready");
    } catch {
      if (request.current === abort) setState("error");
    } finally {
      window.clearTimeout(timer);
    }
  }

  useEffect(() => {
    setSelected(undefined);
    void sync();
    return () => { request.current?.abort(); request.current = undefined; };
  }, [url]);

  return <div className="panel-card bg-settings">
    <label className="field-row">
      <span className="card-label"><Languages size={14} /> {t("她用什么语言回复")}</span>
      <select className="select-input" data-reply-language value={selected ?? ""}
        disabled={state === "pending" || !selected} onChange={e => {
          const next = e.target.value;
          if (next === "default" || isLanguage(next)) void sync(next);
        }}>
        {!selected && <option value="">—</option>}
        <option value="default">{t("日语和中文双语（默认）")}</option>
        {Object.entries(uiLanguages).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
      </select>
    </label>
    <p>{t("回复语言和界面语言可以不同。想听她说话，请在「声线」选择对应语言的音色。")}</p>
    <div role="status" aria-live="polite">
      {state === "error" ? <>{t("无法确认回复语言，请检查本机连接。")}{" "}
        <button type="button" className="ghost-btn" onClick={() => void sync()}>{t("重新读取")}</button></>
        : state === "saved" ? t("从下一轮对话起生效。") : null}
    </div>
  </div>;
}
