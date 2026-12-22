import { useEffect, useRef, useState } from "react";
import { ArrowLeftRight, Languages } from "lucide-react";
import { t, uiLanguages, isLanguage, type UiLanguage } from "../i18n";
import { resolveBackendUrl } from "../services/config";

type Selection = { primary: UiLanguage; translation?: UiLanguage; role_id?: string; legacy?: boolean; preset?: ReplyLanguage };
type ReplyLanguage = UiLanguage | "default" | `${UiLanguage}-${UiLanguage}`;

function decode(language: unknown): Selection {
  // The original mode generates Japanese first, but presents the Chinese translation on top.
  if (language === "default") return { primary: "zh", translation: "ja", legacy: true };
  if (isLanguage(language)) return { primary: language };
  if (typeof language === "string") {
    const parts = language.split("-");
    const [primary, translation] = parts;
    if (parts.length === 2 && isLanguage(primary) && isLanguage(translation) && primary !== translation)
      return { primary, translation };
  }
  throw new Error("Invalid reply language");
}

function encode(primary: UiLanguage, translation?: UiLanguage): ReplyLanguage {
  return translation ? `${primary}-${translation}` : primary;
}

type ConversationProps = { base: string; expectedRoleId?: string; onRoleChanged?: () => void };

export function ConversationSettings({ base, expectedRoleId, onRoleChanged }: ConversationProps) {
  const url = resolveBackendUrl(base, "/api/jkm/conversation-language")
    + (expectedRoleId ? "?role_id=" + encodeURIComponent(expectedRoleId) : "");
  const [selected, setSelected] = useState<Selection>();
  const [state, setState] = useState<"loading" | "pending" | "ready" | "saved" | "switched" | "conflict" | "error">("loading");
  const request = useRef<AbortController>();
  const selection = expectedRoleId === undefined || (expectedRoleId && selected?.role_id === expectedRoleId)
    ? selected : undefined;

  function conflict(next?: ReplyLanguage) {
    setSelected(undefined);
    setState("conflict");
    if (next) onRoleChanged?.();
  }

  async function sync(next?: ReplyLanguage, retryRead = true, switched = false) {
    if (expectedRoleId === "" || (next && !selection)) return;
    request.current?.abort();
    const abort = new AbortController();
    request.current = abort;
    if (!next) setSelected(undefined);
    setState(next ? "pending" : "loading");
    const timer = window.setTimeout(() => abort.abort(), 8000);
    try {
      const response = await fetch(url, {
        redirect: "error", signal: abort.signal, cache: "no-store",
        ...(next && { method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ language: next, role_id: selection?.role_id }) }),
      });
      if (request.current !== abort) return;
      if (abort.signal.aborted) throw new Error();
      if (response.status === 409 && expectedRoleId) return conflict(next);
      if (response.status === 409 && (next || retryRead)) {
        // The character changed while the panel was open. Fetch its own
        // preference and never replay the old character's change.
        if (!next) await new Promise(resolve => window.setTimeout(resolve, 250));
        if (request.current === abort) void sync(undefined, Boolean(next), switched || Boolean(next));
        return;
      }
      if (!response.ok) throw new Error();
      const { language, role_id, default_language } = await response.json();
      if (request.current !== abort) return;
      if (expectedRoleId && role_id !== expectedRoleId) return conflict(next);
      const choice = decode(language);
      if (default_language !== undefined) {
        decode(default_language);
        choice.preset = default_language;
      } else if (next && role_id === selection?.role_id) {
        choice.preset = selection?.preset;
      }
      if (role_id !== undefined && (typeof role_id !== "string" || !role_id)) throw new Error();
      if (next && role_id && role_id !== selected?.role_id) { void sync(undefined, true, true); return; }
      setSelected({ ...choice, role_id: role_id ?? (next ? selected?.role_id : undefined) });
      setState(next ? "saved" : switched ? "switched" : "ready");
    } catch {
      if (request.current === abort) setState("error");
    } finally {
      window.clearTimeout(timer);
    }
  }

  useEffect(() => {
    if (expectedRoleId === "") {
      setSelected(undefined);
      setState("loading");
      return;
    }
    void sync();
    return () => { request.current?.abort(); request.current = undefined; };
  }, [url, expectedRoleId]);

  const disabled = state === "pending" || !selection;
  const { primary, translation, legacy, preset = "default" } = selection ?? {};
  const current = primary && !legacy ? encode(primary, translation) : "default";
  function swap() {
    if (!disabled && primary && translation) void sync(encode(translation, primary));
  }

  return <div className="panel-card bg-settings reply-settings" data-writing={state === "pending"}>
    <div className="reply-heading">
      <div className="card-label"><Languages size={16} aria-hidden="true" />
        {selection?.role_id ? t("当前角色的回复语言") : t("她用什么语言回复")}
      </div>
      {selection && current !== preset && <button type="button" className="reply-reset" data-reply-default
        disabled={disabled} onClick={() => void sync(preset)}>{t("恢复角色默认")}</button>}
    </div>
    <div className="reply-pickers" aria-busy={state === "pending" || state === "loading"}>
      <label className="field-row">
        {legacy ? t("第一行") : t("主语言")}
        <select className="select-input" data-reply-language value={primary ?? ""}
          disabled={disabled} onChange={e => {
            const next = e.target.value;
            if (disabled || !isLanguage(next) || next === primary) return;
            if (next === translation) swap();
            else void sync(encode(next, translation));
          }}>
          {!primary && <option value="">—</option>}
          {Object.entries(uiLanguages).map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select>
      </label>
      <button type="button" className="ghost-btn reply-swap" data-swap-languages
        disabled={disabled || !translation} aria-label={t("互换两种语言")} title={t("互换两种语言")} onClick={swap}>
        <ArrowLeftRight size={16} aria-hidden="true"/>
      </button>
      <label className="field-row">
        {legacy ? t("第二行") : t("第二行翻译")}
        <select className="select-input" data-reply-translation value={translation ?? ""}
          disabled={disabled} onChange={e => {
            const next = e.target.value;
            if (disabled || !primary || next === primary || next === (translation ?? "")) return;
            if (next === "") void sync(primary);
            else if (isLanguage(next)) void sync(encode(primary, next));
          }}>
          <option value="">{primary ? t("不翻译") : "—"}</option>
          {Object.entries(uiLanguages).filter(([id]) => id !== primary)
            .map(([id, title]) => <option key={id} value={id}>{title}</option>)}
        </select>
      </label>
    </div>
    <p>{legacy ? t("默认显示中文翻译和日语原文。多语言声线优先读日语。")
      : translation ? t("她会朗读与声线匹配的那一行。多语言声线优先读第一行。")
        : t("在「声线」选择支持主语言的音色。想看双语字幕，可为第二行选择翻译语言。")}</p>
    <p role="status" aria-live="polite">
      {state === "error" || state === "conflict" ? <>
        {state === "conflict" ? t("当前角色已切换，请核对新角色的设置。") : t("无法确认回复语言，请检查本机连接。")}{" "}
        <button type="button" className="ghost-btn" onClick={() => void sync()}>{t("重新读取")}</button></>
        : state === "switched" ? t("角色已切换，已重新读取回复语言。")
        : state === "saved" ? t("从下一轮对话起生效。") : null}
    </p>
  </div>;
}
