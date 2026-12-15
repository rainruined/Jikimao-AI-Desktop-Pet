import React, { useState } from "react";
import { language, t } from "../i18n";
import { NotebookPen, Check, Trash2 } from "lucide-react";

export type Diary = { role: string; notes: Record<string, string> };
export type Drafts = Map<string, { text: string; previous: string }>;

export function DiaryEntry({ base, diary, selected, drafts, onSaved }: {
  base: string; diary: Diary; selected: string; drafts: Drafts;
  onSaved: (day: string, value: string) => void;
}) {
  const id = JSON.stringify([base, diary.role, selected]);
  const original = diary.notes[selected] ?? "";
  const draft = drafts.get(id);
  const [text, setText] = useState(draft?.text ?? original);
  const [previous, setPrevious] = useState(draft?.previous ?? original);
  const [state, setState] = useState("");
  const [confirm, setConfirm] = useState(false);
  const busy = state === "保存中…";
  const date = language() === "zh" ? selected.split("-").join(" / ") :
    new Date(selected + "T12:00:00").toLocaleDateString(language(), { dateStyle: "medium" });
  const dirty = text !== original;
  const conflict = previous !== original;
  function edit(value: string) {
    setText(value); setState(""); setConfirm(false);
    if (value === original) { drafts.delete(id); setPrevious(original); }
    else drafts.set(id, { text: value, previous });
  }
  async function save(value: string) {
    if (busy || conflict) return;
    setState("保存中…");
    const controller = new AbortController();
    const timer = window.setTimeout(() => controller.abort(), 8000);
    try {
      const res = await fetch(base.replace(/\/$/, "") + "/api/jkm/watch/diary", {
        method: "POST", body: JSON.stringify({ role: diary.role, day: selected, text: value, previous }),
        headers: { "Content-Type": "application/json" }, signal: controller.signal,
      });
      if (res.status === 409) { setState("内容已更新，请刷新后核对。"); return; }
      if (!res.ok) throw Error();
      const saved = await res.json();
      if (typeof saved.text !== "string" || saved.day !== selected) throw Error();
      if (drafts.get(id)?.text === text) drafts.delete(id);
      setConfirm(false); setText(saved.text); setPrevious(saved.text); onSaved(selected, saved.text);
      setState(saved.text ? "已保存到本机" : "已移除");
    } catch { setState("保存失败，草稿还在。请重试。"); }
    finally { window.clearTimeout(timer); }
  }
  return <div className="diary-note">
    <div><NotebookPen size={16}/><strong>{t("我的随记")}</strong><span>{date}</span></div>
    <textarea aria-label={t("我的随记")} maxLength={2000} value={text} disabled={busy} onChange={e => edit(e.target.value)}
      placeholder={t("今天有什么想留下的小事？")} rows={4} />
    <div className="diary-actions">
      <span role="status">{conflict ? t("已有其他修改，草稿已保留。") : confirm ? t("确定删除这一天的随记？") :
        state ? t(state) : dirty ? t("草稿 · {0} / 2000", text.length) : t("只保存在本机，不发给模型")}</span>
      {confirm ? <>
        <button disabled={busy} onClick={()=>setConfirm(false)}>{t("取消")}</button>
        <button disabled={busy} onClick={()=>void save("")}>{t("确认删除")}</button>
      </> : <>
        {(dirty || conflict) && <button disabled={busy} onClick={()=>edit(original)}>{t("撤销草稿")}</button>}
        {original && !dirty && <button title={t("删除随记")} aria-label={t("删除随记")} disabled={busy} onClick={()=>setConfirm(true)}><Trash2 size={14}/></button>}
        <button className="diary-save" disabled={busy || !text.trim() || !dirty || conflict} onClick={()=>void save(text)}>
          <Check size={14}/> {t("保存")}
        </button>
      </>}
    </div>
  </div>;
}
