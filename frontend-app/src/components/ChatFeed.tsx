import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { ArrowDown, CircleAlert, Loader2, Mic, Search, X } from "lucide-react";
import { language, t } from "../i18n";
import { fetchRecentMessages, fetchReplyLanguage } from "../services/api";
import { chatLog, earlier, moment, sentences, spoken, type ChatEntry, type Say } from "../services/chatLog";
import { displayHistory } from "../services/expressionText";
import { localizeNotice } from "../services/localizeNotice";
import type { ChatMessageItem, Live2DModelInfo } from "../types/pet";
import { realm } from "./host";
import "./Chat.css";

type Row = { key: string; role: "human" | "ai"; says: Say[]; at?: number; entry?: ChatEntry };
// The server answers with at most 200 of the latest messages.
const sizes = [60, 120, 200];
const pause = 20 * 60_000;

function stamp(at: number) {
  const day = new Date(at), today = new Date();
  const time: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit", hour12: false };
  return day.toDateString() === today.toDateString() ? day.toLocaleTimeString(language(), time)
    : day.toLocaleString(language(), { month: "short", day: "numeric", ...time });
}
const messages = (value: unknown[]) => (value as ChatMessageItem[]).filter(item =>
  (item?.role === "ai" || item?.role === "human") && typeof item.content === "string" && item.content.trim());

type Props = {
  base: string;
  role: string;
  worn: Live2DModelInfo | null;
  onZoom: (url: string) => void;
  onSend: (text: string) => Promise<boolean>;
};

export function ChatFeed({ base, role, worn, onZoom, onSend }: Props) {
  const entries = useSyncExternalStore(chatLog.subscribe, () => chatLog.entries(role));
  const [size, setSize] = useState(0);
  const [retry, setRetry] = useState(0);
  const [history, setHistory] = useState<{ items: ChatMessageItem[]; full: boolean; chineseFirst: boolean }>();
  const [issue, setIssue] = useState(false);
  const [query, setQuery] = useState<string>();
  const [away, setAway] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const anchor = useRef<number>();

  useEffect(() => {
    if (!role) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 12000);
    let current = true;
    setIssue(false);
    void Promise.all([
      fetchRecentMessages(base, sizes[size], role, controller.signal),
      fetchReplyLanguage(base, role, controller.signal).catch(() => ""),
    ]).then(([items, reply]) => {
      if (current) setHistory({ items: messages(items), full: items.length < sizes[size], chineseFirst: reply === "default" });
    }).catch(() => { if (current) setIssue(true); }).finally(() => window.clearTimeout(timer));
    return () => { current = false; window.clearTimeout(timer); controller.abort(); };
  }, [base, role, size, retry]);

  const rows = useMemo<Row[]>(() => {
    const old = displayHistory(earlier(history?.items ?? [], chatLog.since(role)), worn).map((item, i): Row => ({
      key: "h" + i + ":" + (item.timestamp ?? ""), role: item.role, at: moment(item.timestamp),
      says: item.role === "ai" ? sentences(item.content, history?.chineseFirst) : [{ main: item.content }],
    }));
    return [...old, ...entries.map((entry): Row => ({ key: "s" + entry.id, role: entry.role, at: entry.at, entry,
      says: entry.role === "ai" ? entry.lines.map(spoken) : entry.lines.map(main => ({ main })) }))];
  }, [history, entries, role, worn]);
  const needle = query?.trim().toLowerCase();
  const shown = needle ? rows.filter(row => row.says.some(({ main, sub }) => (main + "\n" + (sub ?? "")).toLowerCase().includes(needle))) : rows;

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (anchor.current !== undefined) { el.scrollTop = el.scrollHeight - anchor.current; anchor.current = undefined; }
    else if (follow.current) el.scrollTop = el.scrollHeight;
  }, [shown.length, history, entries, needle]);
  // The box grows and shrinks with the message being typed. Stay at the end.
  useEffect(() => {
    const el = scroller.current!;
    const observer = new (realm(el).ResizeObserver)(() => { if (follow.current) el.scrollTop = el.scrollHeight; });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const latest = () => {
    follow.current = true;
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  };
  const retryReply = (entry: ChatEntry) => {
    const text = chatLog.retryText(role, entry);
    if (text) void onSend(text);
  };

  return <section className="chat" data-chat-feed={role} aria-label={t("聊天")}>
    <header>
      {query === undefined && <h1>{t("聊天")}</h1>}
      {query === undefined ? <button type="button" className="panel-icon-btn" data-chat-search title={t("搜索聊天记录")} aria-label={t("搜索聊天记录")}
        onClick={() => setQuery("")}><Search size={16}/></button> :
        <label className="desk-filter"><Search size={15}/>
          <input autoFocus value={query} maxLength={160} autoComplete="off" aria-label={t("搜索聊天记录")}
            placeholder={t("在最近 {0} 条消息中查找", rows.length)} onChange={e => setQuery(e.target.value)}
            onKeyDown={e => { if (e.key === "Escape") { e.preventDefault(); setQuery(undefined); } }}/>
          <button type="button" aria-label={t("清空搜索")} onClick={() => setQuery(undefined)}><X size={15}/></button></label>}
    </header>
    <div className="chat-scroll" ref={scroller} tabIndex={0} role="log" onScroll={e => {
      const { scrollHeight, scrollTop, clientHeight } = e.currentTarget;
      follow.current = scrollHeight - scrollTop - clientHeight < 48;
      setAway(!follow.current);
    }}>
      {history && !history.full && size < sizes.length - 1 && !needle && <button type="button" className="chat-older" data-chat-older onClick={() => {
        const el = scroller.current;
        if (el) anchor.current = el.scrollHeight - el.scrollTop;
        setSize(n => n + 1);
      }}>{t("更早的消息")}</button>}
      {issue ? <p className="chat-note" role="status">{t("暂时读不到聊天记录。")}
        <button type="button" onClick={() => setRetry(n => n + 1)}>{t("重试")}</button></p> :
        !history ? <div className="chat-skeleton" aria-hidden="true"><i/><i/><i/></div> :
        !shown.length && <p className="chat-note" role="status">{t(needle ? "没有找到相符的消息。" : "暂无聊天记录")}</p>}
      {shown.map((row, i) => {
        const last = shown[i - 1]?.at;
        const { entry } = row;
        const waiting = entry?.state === "waiting" && !row.says.length;
        return <div className="chat-row" key={row.key}>
          {row.at !== undefined && (last === undefined || row.at - last > pause) && <time>{stamp(row.at)}</time>}
          <div className={"chat-msg " + row.role} data-state={entry?.state} title={row.at === undefined ? undefined : stamp(row.at)}>
            {row.says.map((say, n) => <p key={n} dir="auto">{say.main}{say.sub && <small>{say.sub}</small>}</p>)}
            {entry?.images.map(url => <button key={url} type="button" className="chat-picture" title={t("点击查看大图")} onClick={() => onZoom(url)}>
              <img src={url} alt=""/></button>)}
            {entry?.notice ? <span className={"chat-notice " + entry.notice.status} role="status">
              {entry.notice.status === "running" ? <Loader2 className="cs-spin" size={14}/> : entry.notice.status === "error" ? <CircleAlert size={14}/> : null}
              {localizeNotice(entry.notice.text)}</span> :
              waiting && <span className="chat-dots" role="status" aria-label={t("正在回复")}><i/><i/><i/></span>}
            {entry?.state === "failed" && <span className="chat-notice error" role="status"><CircleAlert size={14}/>{t("回复中断")}
              {chatLog.retryText(role, entry) && <button type="button" onClick={() => retryReply(entry)}>{t("重试")}</button>}</span>}
          </div>
          {entry?.voice && <span className="chat-meta"><Mic size={11}/>{t(entry.voice === "other" ? "别人的声音" : "语音")}</span>}
          {entry?.state === "stopped" && <span className="chat-meta">{t("已打断")}</span>}
        </div>;
      })}
    </div>
    {away && <button type="button" className="chat-latest" onClick={latest} title={t("回到最新")} aria-label={t("回到最新")}><ArrowDown size={16}/></button>}
  </section>;
}
