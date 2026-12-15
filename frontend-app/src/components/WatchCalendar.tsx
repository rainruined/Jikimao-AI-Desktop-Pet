import React, { useEffect, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight, Film, RefreshCw, Stars } from "lucide-react";
import { language, t } from "../i18n";
import "./WatchCalendar.css";
import { DiaryEntry, type Diary, type Drafts } from "./DiaryEntry";

interface Viewing {
  title: string;
  source: "archive" | "legacy" | "short";
  episode?: number | null;
  start: string | null;
  end: string | null;
  continuesFromPrevious: boolean;
  continuesNext: boolean;
  scenes: string[];
  owner: string[];
  assistant: string[];
}

interface WatchDay {
  day: string;
  count: number;
  items: Viewing[];
}

interface WatchMonth {
  startDay: string;
  endDay: string;
  available: boolean;
  truncated: boolean;
  days: WatchDay[];
  olderDay?: string;
  newerDay?: string;
}

const two = (value: number) => String(value).padStart(2, "0");
const dayKey = (date: Date) => [date.getFullYear(), two(date.getMonth() + 1), two(date.getDate())].join("-");
const nowKey = () => dayKey(new Date());
const monthOf = (day: string) => day.slice(0, 7);
const dateAt = (y: number, m: number, d: number) => new Date(y, m - 1, d, 12);

function range(item: Viewing) {
  const start = item.continuesFromPrevious ? t("接着昨晚") : item.start;
  const end = item.continuesNext ? t("次日") : item.end;
  if (start && end && start !== end) return start + " – " + end;
  return start || end || "";
}

function ViewingCard({ item }: { item: Viewing }) {
  return <article className="wc-entry">
    <header>
      <strong>{item.title}</strong>
      {item.episode != null && <span>{t("第 {0} 集", item.episode)}</span>}
    </header>
    <div className="wc-time">
      {range(item) && <span>{range(item)}</span>}
      {item.source === "short" && <span>{t("片段记录")}</span>}
      {item.source === "legacy" && <span>{t("早期笔记")}</span>}
    </div>
    {item.scenes.map((scene, i) => <p key={i}>{scene}</p>)}
    {([["你说", item.owner], ["她说", item.assistant]] as const).map(([label, lines]) =>
      lines.length > 0 && <div key={label} className="wc-words">
        <span>{t(label)}</span>
        <div>{lines.map((line, i) => <p key={i}>{line}</p>)}</div>
      </div>)}
    {!(item.scenes.length || item.owner.length || item.assistant.length) &&
      <p className="wc-muted">{t("这次只记下了观看进度。")}</p>}
  </article>;
}

export function WatchCalendar({ base, drafts }: { base: string; drafts: Drafts }) {
  const [diary, setDiary] = useState<Diary>();
  const [notesError, setNotesError] = useState(false);
  const [today, setToday] = useState(nowKey);
  const [picked, setPicked] = useState("");
  const [cursor, setCursor] = useState("");
  const [loaded, setLoaded] = useState<WatchMonth>();
  const [failed, setFailed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const month = cursor || monthOf(today);
  const [y, m] = month.split("-").map(Number);
  const first = dateAt(y, m, 1);
  const offset = (first.getDay() + 6) % 7;
  const start = dayKey(first);
  const last = dateAt(y, m + 1, 0);
  const end = dayKey(last);
  const page = loaded?.startDay === start ? loaded : undefined;
  const calendar = new Map(page?.days.map(day => [day.day, day]));
  const selected = monthOf(picked) === month ? picked : page?.days[0]?.day || (month === monthOf(today) ? today : start);
  const day = calendar.get(selected);
  const titles = new Set(page?.days.flatMap(d => d.items.map(i => i.title)));
  const goto = (key: string, select = false) => {
    setCursor(monthOf(key) === monthOf(today) ? "" : monthOf(key));
    setPicked(select ? key : "");
  };

  useEffect(() => {
    const tick = () => setToday(nowKey());
    const timer = window.setInterval(tick, 30000);
    window.addEventListener("focus", tick);
    return () => { window.clearInterval(timer); window.removeEventListener("focus", tick); };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 10000);
    let active = true;
    setLoaded(undefined);
    setFailed(false);
    const query = new URLSearchParams({ start, end });
    void fetch(base.replace(/\/$/, "") + "/api/jkm/watch/calendar?" + query, {
      signal: controller.signal, cache: "no-store",
    }).then(async response => {
      if (!response.ok) throw new Error("calendar");
      const next = await response.json() as WatchMonth;
      if (!next.available || next.startDay !== start || next.endDay !== end || !Array.isArray(next.days))
        throw new Error("calendar unavailable");
      if (active) setLoaded(next);
    }).catch(() => { if (active) setFailed(true); }).finally(() => window.clearTimeout(timer));
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [base, start, end, today, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    setNotesError(false);
    setDiary(undefined);
    const timer = window.setTimeout(() => controller.abort(), 10000);
    void fetch(base.replace(/\/$/, "") + "/api/jkm/watch/diary?month=" + month, {
      signal:controller.signal, cache:"no-store"
    }).then(async res => {
      if (!res.ok) throw Error();
      const value = await res.json() as Diary;
      if (!value?.role || !value?.notes || typeof value.notes !== "object") throw Error();
      if (active) setDiary(value);
    }).catch(() => { if (active) setNotesError(true); }).finally(() => window.clearTimeout(timer));
    return () => { active = false; controller.abort(); window.clearTimeout(timer); };
  }, [base, month, refresh]);

  // Keep date keys independent of presentation so notes and drafts survive locale changes.
  const locale = language();
  const selectedDay = Number(selected.slice(-2));
  const heading = selected === today ? t("今天") :
    today === dayKey(dateAt(y, m, selectedDay + 1)) ? t("昨天") :
    locale === "zh" ? m + " 月 " + selectedDay + " 日" :
    dateAt(y, m, selectedDay).toLocaleDateString(locale, { month: "long", day: "numeric" });
  const monthTitle = locale === "zh" ? y + " 年 " + m + " 月" :
    first.toLocaleDateString(locale, { year: "numeric", month: "long" });
  const weekdays = new Intl.DateTimeFormat(locale, { weekday: locale === "en" ? "short" : "narrow" });
  const fullDate = new Intl.DateTimeFormat(locale, { dateStyle: "long" });
  return <section className="watch-calendar" aria-label={t("日记")}>
    <div className="wc-bar">
      <h3><CalendarDays size={16} />{t("日记")}</h3>
      <button onClick={() => goto(today, true)} title={t("回到今天")}>{t("今天")}</button>
      <button className="wc-icon" onClick={() => setRefresh(n => n + 1)} title={t("刷新记录")} aria-label={t("刷新记录")}>
        <RefreshCw size={13} />
      </button>
    </div>
    <div className="wc-sheet">
      <div className="wc-month">
        <button className="wc-icon" title={t("上个月")} aria-label={t("上个月")} disabled={month <= "1971-01"}
          onClick={() => goto(dayKey(dateAt(y, m - 1, 1)))}><ChevronLeft size={16} /></button>
        <strong>{monthTitle}</strong>
        <button className="wc-icon" title={t("下个月")} aria-label={t("下个月")} disabled={month >= monthOf(today)}
          onClick={() => goto(dayKey(dateAt(y, m + 1, 1)))}><ChevronRight size={16} /></button>
      </div>
      <div className="wc-grid">
        {Array.from({ length: 7 }, (_, i) => <span key={i}>{weekdays.format(dateAt(y, m, 1 - offset + i))}</span>)}
        {Array.from({ length: offset }, (_, n) => <i key={"blank" + n} />)}
        {Array.from({ length: last.getDate() }, (_, n) => {
          const key = month + "-" + two(n + 1);
          const note = calendar.get(key);
          const hasNote = !!diary?.notes[key];
          const date = locale === "zh" ? key : fullDate.format(dateAt(y, m, n + 1));
          const label = date + (hasNote ? t("，有随记") : "") + (note ? t("，一起看了 {0} 次", note.count) : "");
          return <button key={key} type="button" aria-label={label}
            title={note ? Array.from(new Set(note.items.map(it => it.title))).join(" · ") : date}
            onClick={() => setPicked(key)} disabled={key > today}
            aria-pressed={key === selected} aria-current={key === today ? "date" : undefined}
            data-note={hasNote ? "yes" : undefined} data-watched={note ? "yes" : undefined}>{n + 1}</button>;
        })}
      </div>
      {page && <div className="wc-month-foot">
        <span>{page.days.length ? t("同看 {0} 天 · {1} 部", page.days.length, titles.size) : t("当月暂无共同观看")}</span>
        {page.olderDay && <button onClick={() => goto(page.olderDay!, true)}>{t("更早记录")}</button>}
        {page.newerDay && <button onClick={() => goto(page.newerDay!, true)}>{t("后续记录")}</button>}
      </div>}
    </div>
    <div className="wc-timeline">
      {diary && <DiaryEntry key={diary.role + selected} base={base} diary={diary} selected={selected} drafts={drafts}
        onSaved={(day, value) => setDiary(prev => prev && { ...prev, notes: { ...prev.notes, [day]: value } })} />}
      {notesError && <p className="wc-muted">{t("本机随记暂不可用。")}<button onClick={()=>setRefresh(n=>n+1)}>{t("重试")}</button></p>}
      {failed ? <p className="wc-empty">{t("暂时读不到这位角色的记录。")}<button onClick={() => setRefresh(n => n + 1)}>{t("重试")}</button></p>
        : !page ? <p className="wc-empty">{t("正在翻看本机笔记…")}</p>
        : <>
          {page.truncated && <p className="wc-muted">{t("本月记录较多，只显示最近的一部分。")}</p>}
          {day ? <>
            <h4><Film size={14} />{heading}<span>{t("一起看了 {0} 次", day.count)}</span></h4>
            {day.items.map((item, i) => <ViewingCard key={selected + i} item={item} />)}
          </> : <div className="wc-empty">
            <Stars size={20} />
            <strong>{t("{0}还没有共同观看记录", heading)}</strong>
            <p>{t(page.days.length ? "点亮过的日期可以回看当天的故事。" : "可以在这里写随记，或和她一起看点什么。")}</p>
          </div>}
        </>}
    </div>
    <p className="wc-hint">{t("◆ 随记　● 共同观看　·　当前角色的本地记录")}</p>
  </section>;
}
