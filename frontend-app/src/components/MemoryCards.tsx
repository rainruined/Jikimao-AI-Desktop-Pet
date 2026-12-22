import { useEffect, useRef, useState } from "react";
import { Archive, BookHeart, BookOpen, Check, Leaf, Pin, Plus, RefreshCw, Search, Sparkles, X } from "lucide-react";
import { t } from "../i18n";
import { CardError, readMemories, tiers, writeMemory, type Card, type Memories, type Tier } from "../services/memoryCards";
import { DeskDialog } from "./DeskDialogs";
import "./MemoryCards.css";

const labels = { core: "核心约定", profile: "长期偏好", recent: "最近动态" };
const examples = { core: "比如，不要提前告诉我故事的结局", profile: "比如，我喝咖啡喜欢加燕麦奶", recent: "比如，这周在学弹吉他" };
const icons = { core: Pin, profile: BookHeart, recent: Leaf };
type Props = {base: string; roleId: string; onDiary: () => void};

export function MemoryCards(props: Props) {
  // Reset even when two characters have the same name. Neither a search
  // string nor a half-written memory should outlive its original editor.
  return <Notebook {...props} key={JSON.stringify([props.base, props.roleId])}/>;
}

function Notebook({ base, roleId, onDiary }: Props) {
  const [snapshot, setSnapshot] = useState<Memories>();
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  const [writing, setWriting] = useState(false);
  const [editor, setEditor] = useState(false);
  const [tier, setTier] = useState<Tier>("profile");
  const [note, setNote] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Tier | "all">("all");
  const [archive, setArchive] = useState<Card>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [readError, setReadError] = useState("");
  const write = useRef<AbortController>();
  const field = useRef<HTMLInputElement>(null);
  const newNote = useRef<HTMLButtonElement>(null);
  const count = Array.from(note).length;
  useEffect(() => () => { write.current?.abort(); write.current = undefined; }, []);
  useEffect(() => {
    if (!roleId) { setLoading(false); setReadError("请等待桌面角色连接。"); return; }
    const controller = new AbortController();
    let live = true;
    const timer = window.setTimeout(() => controller.abort(), 8000);
    setReadError(""); setLoading(true);
    void readMemories(base, roleId, controller.signal).then(result => {
      if (live) setSnapshot(result);
    }).catch(e => {
      if (!live) return;
      setSnapshot(undefined);
      setReadError(e instanceof CardError && e.kind === "changed" ? "角色已切换，请刷新后重试。" : "没能读取记忆，请检查本机服务后刷新。");
    }).finally(() => {
      window.clearTimeout(timer);
      if (live) setLoading(false);
    });
    return () => { live = false; controller.abort(); window.clearTimeout(timer); };
  }, [revision, base, roleId]);
  useEffect(() => { if (editor) field.current?.focus(); }, [editor]);

  async function save(target?: Card) {
    if (loading || write.current || !roleId || !snapshot || (!target && (!note.trim() || count > 240))) return;
    const request = new AbortController();
    write.current = request;
    const timer = window.setTimeout(() => request.abort(), 12000);
    setWriting(true); setError(""); setNotice("");
    try {
      const result = await writeMemory(base, roleId, request.signal, target || { tier, text: note.trim() }, !!target);
      if (write.current !== request) return;
      if (target) {
        setArchive(undefined);
        setNotice("已归档，原来的聊天记录还在。");
      } else {
        setNotice(result.added ? "记下了。" : "已经记过这件事了。");
        setEditor(false); setNote(""); setQuery(""); setFilter(result.tier);
        window.requestAnimationFrame(() => newNote.current?.focus());
      }
      setSnapshot(undefined); setLoading(true); setRevision(n => n + 1);
    } catch (e) {
      if (write.current !== request) return;
      const kind = e instanceof CardError ? e.kind : "unavailable";
      if (kind === "changed") { setSnapshot(undefined); setArchive(undefined); setReadError("角色已切换，请刷新后重试。"); }
      else if (kind === "conflict") setError("无法单独归档这一条。请刷新记忆，检查是否已更新或与其他记忆重叠。");
      else if (kind === "invalid") setError("这条内容无法保存。请用一句话，不要包含密钥、敏感信息或格式标记。");
      else setError("还不能确认结果。请刷新记忆核对后再试。");
    } finally {
      window.clearTimeout(timer);
      if (write.current === request) { write.current = undefined; setWriting(false); }
    }
  }

  const cards = snapshot?.cards || [];
  const matches = cards.filter(item => (filter === "all" || item.tier === filter) &&
    item.text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()));
  const busy = loading || writing;
  return <section className="memory-book" data-memory-role={roleId} data-writing={writing} data-unsaved={!!note.trim()}>
    <header>
      <p>{t("聊天时会参考这些内容。")}</p>
      <div className="memory-actions">
        <button type="button" className="panel-icon-btn" aria-label={t("刷新")} title={t("刷新")} disabled={!roleId || busy}
          onClick={() => { setNotice(""); setError(""); setRevision(n => n + 1); }}><RefreshCw size={16}/></button>
        <button type="button" data-add-memory className="primary-btn" ref={newNote} disabled={!snapshot || busy}
          onClick={() => {
            if (editor) { field.current?.focus(); return; }
            setTier(filter === "all" ? "profile" : filter); setNotice(""); setError(""); setEditor(true);
          }}><Plus size={17}/>{t("记一件事")}</button>
      </div>
    </header>
    {editor && <form className="panel-card memory-editor" onSubmit={e => { e.preventDefault(); void save(); }}>
      <div>
        <select className="select-input" aria-label={t("记忆分类")} value={tier} disabled={writing}
          onChange={e => setTier(e.target.value as Tier)}>
          {tiers.map(id => <option key={id} value={id}>{t(labels[id])}</option>)}
        </select>
        <input ref={field} data-memory-text aria-label={t("记一件事")} placeholder={t(examples[tier])}
          value={note} onChange={e => { setNote(e.target.value); setError(""); }} autoComplete="off"
          disabled={writing} aria-invalid={count > 240} onKeyDown={e => {
            if (e.key === "Enter" && (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229)) e.preventDefault();
          }}/>
        <span className="memory-length" data-limit={count > 240}>{count} / 240</span>
      </div>
      <p>{t("记忆保存在本机，聊天时可能会发给所选模型。请勿填写密码或密钥。")}</p>
      <footer>
        <button type="button" className="ghost-btn" disabled={writing} onClick={() => {
          setEditor(false); setNote(""); setError(""); newNote.current?.focus();
        }}><X size={15}/>{t("取消")}</button>
        <button type="submit" data-save-memory className="primary-btn"
          disabled={busy || count > 240 || !note.trim() || !snapshot}><Check size={15}/>{t("记住")}</button>
      </footer>
    </form>}
    {notice && <p className="memory-saved" role="status">{t(notice)}</p>}
    {readError && <p role="alert">{t(readError)}</p>}
    {error && !archive && <p role="alert">{t(error)}</p>}
    {loading && <p role="status">{t("读取中…")}</p>}
    {snapshot && <>
      {!!cards.length && <div className="memory-toolbar">
        <div role="group" aria-label={t("记忆分类")}>
          {(["all", ...tiers] as const).map(id => <button key={id} data-tier={id} aria-pressed={filter === id}
            onClick={() => setFilter(id)}>{t(id === "all" ? "全部" : labels[id])}
            <span>{id === "all" ? cards.length : cards.filter(c => c.tier === id).length}</span></button>)}
        </div>
        <label className="desk-filter"><Search size={16}/><input type="search" value={query}
          placeholder={t("搜索记忆")} aria-label={t("搜索记忆")} onChange={e => setQuery(e.target.value)} autoComplete="off"/></label>
      </div>}
      {matches.length > 0 ? <div className="memory-grid">
        {matches.map(({tier: id, text}) => {
          const Icon = icons[id];
          return <article className="panel-card" data-card-tier={id} key={id + ":" + text}>
            <div><Icon size={15}/>{t(labels[id])}
              <button type="button" className="panel-icon-btn" disabled={busy || editor} title={t("归档")} aria-label={t("归档")}
                onClick={() => { setArchive({tier:id, text}); setError(""); setNotice(""); }}><Archive size={16}/></button>
            </div>
            <p dir="auto">{text}</p>
          </article>;
        })}
      </div> : <div className="memory-empty">
        <Sparkles size={28} strokeWidth={1.5}/>
        <h3>{t(cards.length ? "没有匹配的记忆。" : "暂无记忆")}</h3>
        {!cards.length ? <p>{t("可以记下喜好、习惯或约定。")}</p> :
          <button className="ghost-btn" onClick={() => { setFilter("all"); setQuery(""); }}>{t("清除筛选")}</button>}
      </div>}
      {snapshot.truncated && <p>{t("这里只展示部分记忆，搜索范围是当前列表。")}</p>}
    </>}
    <button className="memory-diary" type="button" disabled={writing} onClick={onDiary}>
      <BookOpen size={16}/>{t("写随记（不发给模型）")}
    </button>
    {archive && <DeskDialog title={t("归档这条记忆？")} busy={writing} warning
      onClose={() => { setArchive(undefined); setError(""); }}>
      <blockquote dir="auto">{archive.text}</blockquote>
      <p>{t("归档后，这一条会移出角色的活跃记忆。原来的聊天记录会保留。")}</p>
      {error && <p role="alert">{t(error)}</p>}
      <div className="desk-confirm">
        <button type="button" data-initial-focus className="ghost-btn" disabled={writing}
          onClick={() => { setArchive(undefined); setError(""); }}>{t("取消")}</button>
        <button type="button" data-archive-memory className="primary-btn" disabled={writing || !!error}
          onClick={() => void save(archive)}>{t("归档")}</button>
      </div>
    </DeskDialog>}
  </section>;
}
