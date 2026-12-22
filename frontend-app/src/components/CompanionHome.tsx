import { useEffect, useLayoutEffect, useRef, useState, type MutableRefObject } from "react";
import { AudioLines, Check, ChevronRight, CircleAlert, History, KeyRound, Languages, Mic, MicOff, PictureInPicture2,
  Settings2, Shirt, Tv, WandSparkles } from "lucide-react";
import { language, t } from "../i18n";
import { chooseTheme, palettes, type ThemeChoice } from "../services/companion";
import type { Figure } from "../services/modelPortrait";
import type { Live2DModelInfo } from "../types/pet";
import { ChatFeed } from "./ChatFeed";
import { Composer } from "./Composer";
import { LiveFigure, StillFigure } from "./LiveFigure";
import type { PreviewActions } from "./StudioPreview";
import { useHost } from "./host";
import { useTheme, type Companion } from "./useCompanion";
import { Sky, useNow } from "./StarDial";
import "./CompanionHome.css";

// One picker for every place that offers a colour. A saved character writes to
// the shared store. A draft passes its own value because it has no id yet.
export function ThemeSwatches({ role, draft, onIssue }: {
  role: string; draft?: { choice: ThemeChoice; palette: string; pick: (value: ThemeChoice) => void }; onIssue?: () => void;
}) {
  const saved = useTheme(role);
  const { choice, palette } = draft ?? saved;
  const pick = (value: ThemeChoice) => {
    if (draft) draft.pick(value);
    else if (!chooseTheme(role, value)) onIssue?.();
  };
  const off = !draft && !role;
  return <div className="desk-swatches" role="group" aria-label={t("角色主题")} data-theme-picker>
    {palettes.map(({ id, label }) =>
      <button key={id} data-swatch={id} data-theme={id} type="button" disabled={off}
        title={t(label)} aria-label={t(label)} aria-pressed={choice === id}
        data-current={palette === id || undefined} onClick={() => pick(id)}>
        {palette === id && <Check size={13} strokeWidth={3.2} aria-hidden="true"/>}
      </button>)}
    <button className="theme-auto" type="button" disabled={off} aria-pressed={choice === "auto"}
      title={t("自动配色")} onClick={() => pick("auto")}><WandSparkles size={14} aria-hidden="true"/>{t("自动配色")}</button>
  </div>;
}

// A colour is chosen once and then left alone, so it waits behind one button.
function ThemeMenu({ role, onIssue }: { role: string; onIssue: () => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const host = useHost();
  useEffect(() => {
    if (!open) return;
    const outside = (e: PointerEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    host.addEventListener("pointerdown", outside);
    return () => host.removeEventListener("pointerdown", outside);
  }, [open, host]);
  return <div className="theme-menu" ref={box} onKeyDown={e => {
    if (e.key === "Escape" && open) { e.preventDefault(); setOpen(false); }
  }}>
    {open && <div className="theme-card"><ThemeSwatches role={role} onIssue={onIssue}/></div>}
    <button type="button" className="desk-pill" data-theme-menu aria-expanded={open} disabled={!role} onClick={() => setOpen(!open)}>
      <i aria-hidden="true"/>{t("主题色")}</button>
  </div>;
}

function Greeting() {
  const now = useNow();
  const hour = now.getHours();
  const label = hour < 5 ? "夜深了" : hour < 12 ? "早上好" : hour < 18 ? "下午好" : "晚上好";
  return <header className="desk-greeting">
    <h1>{t(label)}</h1>
    <time>{now.toLocaleDateString(language(), { month: "long", day: "numeric", weekday: "long" })}
      <b>{now.toLocaleTimeString(language(), { hour: "2-digit", minute: "2-digit", hour12: false })}</b></time>
  </header>;
}

export interface HomeProps {
  companion: Companion;
  role: string;
  name: string;
  base: string;
  model: Live2DModelInfo | null;
  figure?: Figure;
  fallback?: "core" | "model";
  connected: boolean;
  micOn: boolean;
  watching: boolean;
  chat: boolean;
  busy: boolean;
  drafts: Map<string, string>;
  draftKey: string;
  performer: MutableRefObject<PreviewActions | null>;
  onSend: (text: string) => Promise<boolean>;
  onInterrupt: () => void;
  onChat: (open: boolean) => void;
  onZoom: (url: string) => void;
  onToggleMic: () => void;
  onToggleWatch: () => void;
  onPopOut: () => void;
  onStudio?: () => void;
  onModels: () => void;
  onLanguage: () => void;
  onVoice: () => void;
  onRefresh: () => void;
  onThemeIssue: () => void;
}

export function CompanionHome({ companion, role, name, base, model, figure, fallback, connected, micOn, watching, chat, busy,
  drafts, draftKey, performer, onSend, onInterrupt, onChat, onZoom, onToggleMic, onToggleWatch, onPopOut, onStudio, onModels,
  onLanguage, onVoice, onRefresh, onThemeIssue }: HomeProps) {
  const { state, model: chatModel } = companion.summary;
  const ready = state === "ready";
  const missing = state === "missing";
  const waiting = state === "pending" && connected;
  const locked = !connected || !role;

  // Sending turns the page into the conversation. The box glides to its new
  // place instead of jumping, so the eyes never lose what was being typed in.
  const box = useRef<HTMLDivElement>(null);
  const before = useRef<{ top: number; chat: boolean }>();
  const host = useHost();
  useLayoutEffect(() => {
    const el = box.current!;
    const top = el.getBoundingClientRect().top, last = before.current;
    if (last && last.chat !== chat && Math.abs(last.top - top) > 2 && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)
      el.animate([{ transform: `translateY(${last.top - top}px)` }, { transform: "none" }], { duration: 340, easing: "cubic-bezier(.2,.8,.2,1)" });
    before.current = { top, chat };
  });
  useEffect(() => {
    if (!chat) return;
    // Escape first leaves the conversation, then the console.
    const back = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.isComposing || e.defaultPrevented || host.document.querySelector("dialog[open],.lightbox-backdrop,.theme-card")) return;
      if ((e.target as HTMLElement | null)?.closest?.(".chat > header")) return;
      e.preventDefault();
      onChat(false);
    };
    host.addEventListener("keydown", back, true);
    return () => host.removeEventListener("keydown", back, true);
  }, [chat, onChat, host]);

  const tools = <>
    <button type="button" className="composer-tool" data-home-mic disabled={locked && !micOn} aria-pressed={micOn} onClick={onToggleMic}
      title={t(micOn ? "关闭麦克风" : "打开麦克风")}>
      {micOn ? <Mic size={17}/> : <MicOff size={17}/>}<span>{t(micOn ? "麦克风已开" : "开麦")}</span>
    </button>
    <button type="button" className="composer-tool" data-home-watch disabled={locked && !watching} aria-pressed={watching} onClick={onToggleWatch}
      title={t("一起看会分享电脑画面，可能产生模型费用。")}>
      <Tv size={17}/><span>{t(watching ? "结束一起看" : "一起看")}</span>
    </button>
    <button type="button" className="composer-tool" data-home-chat disabled={locked} onClick={onPopOut}
      title={t("在桌面上打字")}><PictureInPicture2 size={16}/><span>{t("桌面打字")}</span></button>
  </>;

  return <section className="desk-home scene" data-companion-home data-chat={chat || undefined} aria-label={t("陪伴")}>
    <Sky role={role}/>
    <div className="desk-figure" data-has-portrait={!!figure}>
      {figure && model ? <LiveFigure key={role + model.name} base={base} model={model} figure={figure} still={!!fallback} performer={performer}/> :
        figure ? <StillFigure figure={figure}/> :
        <div className="desk-initial" aria-hidden="true">{Array.from(name)[0] || "✦"}</div>}
    </div>
    <div className="desk-signature">
      <strong title={name}><bdi>{name || t("正在连接…")}</bdi></strong>
      <div>
        <ThemeMenu role={role} onIssue={onThemeIssue}/>
        {onStudio && <button type="button" className="desk-pill" data-home-studio onClick={onStudio}>
          <Shirt size={15} aria-hidden="true"/>{t("设定与换装")}
        </button>}
      </div>
    </div>
    <div className="desk-controls">
      {chat ? <ChatFeed key={role} base={base} role={role} worn={model} onZoom={onZoom} onSend={onSend}/> : <Greeting/>}
      {fallback && !chat && <button className="desk-recovery" onClick={onStudio} disabled={!onStudio}>
        <CircleAlert size={17}/>{t("正在使用轻量立绘，去工坊检查原立绘")}<ChevronRight size={16}/>
      </button>}
      <div ref={box}><Composer key={draftKey} name={name} drafts={drafts} draftKey={draftKey} connected={!locked} busy={busy}
        chatState={state} samples={!chat} tools={tools} onSend={onSend} onInterrupt={onInterrupt}/></div>
      {watching && chat && <p className="desk-caption" role="status">{t("正在共享屏幕，控制台也会出现在画面里。")}</p>}
      {!chat && <>
        {(watching || (!ready && !waiting && !missing)) && <p className="desk-caption" role="status">
          {t(watching ? "正在共享屏幕。" : locked ? "桌宠正在重新连接，请稍等。" :
            state === "paused" ? "代理已暂停。确认风险后，才能继续使用代理聊天。" :
            state === "invalid" ? "未能载入连接设置，请先检查本机配置。" : "暂时读不到模型设置。可以重新读取。")}
        </p>}
        <div className="desk-actions">
          <button type="button" data-home-history disabled={!role} onClick={() => onChat(true)}>
            <History size={18}/><span>{t("聊天记录")}</span><small/><ChevronRight size={16}/>
          </button>
          <button type="button" data-home-model disabled={locked} data-todo={missing || undefined}
            onClick={state === "unavailable" ? onRefresh : onModels}>
            {ready ? <Settings2 size={18}/> : <KeyRound size={18}/>}
            <span>{t(ready || waiting ? "聊天模型" : state === "unavailable" ? "重新读取设置" : "连接聊天模型")}</span>
            <small>{ready ? chatModel : t(waiting ? "正在读取聊天设置…" : "云端 API · 本地模型 · CLIProxy")}</small>
            <ChevronRight size={16}/>
          </button>
          <button type="button" data-home-language onClick={onLanguage} disabled={locked}>
            <Languages size={18}/><span>{t("回复语言")}</span><small>{t("单语对话或双语字幕")}</small><ChevronRight size={16}/>
          </button>
          <button type="button" data-home-voice onClick={onVoice} disabled={locked}>
            <AudioLines size={18}/><span>{t("声线")}</span><small>{t("选音色与试听")}</small><ChevronRight size={16}/>
          </button>
        </div>
      </>}
    </div>
  </section>;
}
