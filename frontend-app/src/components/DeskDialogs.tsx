import { useEffect, useRef, useState, type ReactNode } from "react";
import { ArrowRight, ChevronRight, Loader2, Plus, RotateCcw, Search, Trash2, X } from "lucide-react";
import { roleDisplayName, t } from "../i18n";
import { modelLabel, type CompanionRole, type KnownRole } from "../services/companion";
import type { Jump } from "../services/consoleView";
import type { DeletedRole, Roster } from "../services/studio";
import { StarDial } from "./StarDial";
import { useAvatar, useTheme } from "./useCompanion";

export function DeskDialog({ title, children, onClose, busy, warning, className = "" }: {
  title: string; children: ReactNode; onClose: () => void; busy?: boolean; warning?: boolean; className?: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current!;
    el.showModal();
    el.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => el.close();
  }, []);
  return <dialog className={"desk-dialog " + className} ref={dialog} aria-label={title} role={warning ? "alertdialog" : "dialog"}
    onKeyDown={event => event.stopPropagation()}
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}
    onClick={event => {
      if (busy || event.target !== event.currentTarget) return;
      const {left, right, top, bottom} = event.currentTarget.getBoundingClientRect();
      if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) onClose();
    }}>
    <header><h2>{title}</h2>
      <button className="panel-icon-btn" type="button" disabled={busy} onClick={onClose} aria-label={t("关闭")}><X size={18}/></button>
    </header>
    {children}
  </dialog>;
}

export function RoleFace({ id, name }: { id: string; name: string }) {
  const face = useAvatar(id);
  return <span className="role-face" aria-hidden="true">
    {face ? <img src={face} alt="" draggable={false}/> : <b>{Array.from(name)[0] || "✦"}</b>}
  </span>;
}

function RoleTile({ role, here, onPick, onDelete }: { role: CompanionRole; here: boolean; onPick: () => void; onDelete?: () => void }) {
  // Each card wears its own character's colours, never the current page's.
  const { palette } = useTheme(role.id);
  const name = roleDisplayName(role.id, role.name);
  return <div className="role-tile" data-theme={palette}>
    <button type="button" data-switch-role={role.id} aria-pressed={here} onClick={onPick}>
      <span className="role-stars" aria-hidden="true"><StarDial role={role.id} clock={false}/></span>
      <RoleFace id={role.id} name={name}/>
      <span className="role-words"><bdi>{name}</bdi>
        <small>{!role.needs_setup && modelLabel(role) || t("未设置模型")}</small></span>
      {here && <em>{t("当前")}</em>}
    </button>
    {onDelete && <button type="button" className="role-remove" data-delete-role={role.id} onClick={onDelete}
      title={t("删除角色")} aria-label={t("删除角色") + " · " + name}><Trash2 size={16}/></button>}
  </div>;
}

// Whoever was deleted lately. Nothing of hers is gone until her days run out.
function RoleBin({ roles, start, onRestore, onErase }: {
  roles: DeletedRole[]; start: boolean; onRestore: (role: DeletedRole) => Promise<void>; onErase: (role: DeletedRole) => void;
}) {
  const [busy, setBusy] = useState("");
  const [open, setOpen] = useState(start);
  useEffect(() => { if (start) setOpen(true); }, [start]);
  return <details className="role-bin" data-role-bin open={open} onToggle={e => setOpen(e.currentTarget.open)}>
    <summary><ChevronRight size={15} aria-hidden="true"/>{t("最近删除")}<small>{roles.length}</small></summary>
    {roles.map(role => <div key={role.id}>
      <RoleFace id={role.id} name={role.name}/>
      <span><bdi>{role.name}</bdi><small>{t(role.days_left > 0 ? "{0} 天后清除" : "即将清除", role.days_left)}</small></span>
      <button type="button" data-restore-role={role.id} disabled={!!busy} onClick={() => {
        setBusy(role.id);
        void onRestore(role).finally(() => setBusy(""));
      }}>{busy === role.id ? <Loader2 className="cs-spin" size={14}/> : <RotateCcw size={14}/>}{t("恢复")}</button>
      <button type="button" className="role-erase" data-erase-role={role.id} disabled={!!busy} onClick={() => onErase(role)}
        title={t("彻底删除")} aria-label={t("彻底删除") + " · " + role.name}><Trash2 size={15}/></button>
    </div>)}
  </details>;
}

export function DeleteRole({ name, days, heir, forever, onDelete, onClose }: {
  name: string; days: number; heir?: string; forever?: boolean; onDelete: () => Promise<string>; onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState("");
  return <DeskDialog title={t(forever ? "彻底删除「{0}」？" : "删除「{0}」？", name)} onClose={onClose} busy={busy} warning>
    <p>{forever ? t("聊天、记忆、日记和图片会从这台电脑上清除，无法恢复。")
      : t("设定、聊天、记忆、日记和图片会一起删除。{0} 天内可以在「最近删除」里恢复。", days)}
      {heir && <> {t("删除后切换到 {0}。", heir)}</>}</p>
    {issue && <p role="alert">{t(issue)}</p>}
    <div className="desk-confirm">
      <button data-initial-focus type="button" className="ghost-btn" disabled={busy} onClick={onClose}>{t("取消")}</button>
      <button type="button" data-confirm-delete className="danger-btn" disabled={busy} onClick={() => {
        setBusy(true); setIssue("");
        void onDelete().then(reason => { if (reason) { setIssue(reason); setBusy(false); } });
      }}>{busy && <Loader2 className="cs-spin" size={15}/>}{t(forever ? "彻底删除" : "删除")}</button>
    </div>
  </DeskDialog>;
}

// The only place to choose a character. Picking someone brings her to the
// desktop and hands her the whole console: colours, memories, voice and keys.
export function RolePicker({ roles, active, roster, binOpen, onSwitch, onClose, onCreate, onDelete, onRestore, onErase }: {
  roles: CompanionRole[]; active: string; roster?: Roster; binOpen: boolean; onSwitch: (role: KnownRole) => void; onClose: () => void; onCreate: () => void;
  onDelete: (role: KnownRole) => void; onRestore: (role: DeletedRole) => Promise<void>; onErase: (role: DeletedRole) => void;
}) {
  const [filter, setFilter] = useState("");
  // The list of names arrives a moment after someone was deleted.
  const listed = roles.filter(role => !roster?.deleted.some(gone => gone.id === role.id));
  const query = filter.trim().toLocaleLowerCase();
  const matches = listed.filter(role => role.name.toLocaleLowerCase().includes(query) ||
    roleDisplayName(role.id, role.name).toLocaleLowerCase().includes(query));
  return <DeskDialog title={t("切换角色")} onClose={onClose} className="role-drawer">
    {listed.length > 6 && <label className="desk-filter"><Search size={16}/>
      <input data-initial-focus placeholder={t("搜索角色")} aria-label={t("搜索角色")} autoComplete="off"
        value={filter} onChange={e => setFilter(e.target.value)}/>
    </label>}
    <div className="desk-list role-list">
      {matches.map(role => <RoleTile key={role.id} role={role} here={role.id === active}
        onPick={() => role.id === active ? onClose() : onSwitch(role)}
        onDelete={roster && role.id !== roster.owner ? () => onDelete({ id: role.id, name: role.name }) : undefined}/>)}
      {matches.length === 0 && !!filter && <p>{t("没有匹配的角色。")}</p>}
      {!!roster?.deleted.length && <RoleBin roles={roster.deleted} start={binOpen} onRestore={onRestore} onErase={onErase}/>}
    </div>
    <button type="button" className="role-new" data-new-role onClick={onCreate}>
      <Plus size={18}/>{t("新建角色")}
    </button>
  </DeskDialog>;
}

export function SettingsFinder({ onVisit, onClose, studio }: {
  onVisit: (id: Jump) => void; onClose: () => void; studio: boolean;
}) {
  const [filter, setFilter] = useState("");
  const [index, setIndex] = useState(0);
  const all: [Jump, string, string][] = [
    ["model", "聊天模型", "API、密钥、本地模型和代理"],
    ["language", "回复语言", "双语字幕和翻译"],
    ["audio", "麦克风与界面", "声纹、音量、开麦、浅色深色和悬浮按钮"],
    ["voice", "声线", "选音色与试听"],
    ["tools", "工具权限", "联网、浏览器、键盘、鼠标和剪贴板"],
    ["companion", "陪看与用量", "看视频、主动搭话、用量上限和响应耗时"],
    ["studio", "角色工坊", "新建和删除角色、人设、主题色、换装和导入 Live2D"],
    ["skins", "桌面外观", "大小、位置、全身半身和跳舞"],
    ["owner", "我的称呼", "名字、网名和全局称呼"],
    ["memory", "记忆", "查看记忆、偏好和近况"],
    ["watch", "日记", "日历、随记和观看记录"],
    ["chat", "聊天", "打字、开麦和查看记录"],
    ["feed", "图库", "角色画过的图"],
    ["home", "陪伴", "首页"],
  ];
  const items = all.filter(([id, label, description]) =>
    (studio || !["home","chat","studio","memory"].includes(id)) &&
    [t(label), t(description), label, description, id, id === "model" ? "Gemini Grok DeepSeek OpenAI CLIProxy Ollama" : ""]
      .join(" ").toLocaleLowerCase().includes(filter.trim().toLocaleLowerCase()));
  const container = useRef<HTMLDivElement>(null);
  useEffect(() => {
    container.current?.querySelector("[aria-selected=true]")?.scrollIntoView({block:"nearest"});
  }, [filter, index]);
  return <DeskDialog title={t("查找功能")} onClose={onClose} className="finder">
    <label className="desk-filter">
      <Search size={17}/>
      <input type="search" role="combobox" aria-autocomplete="list" aria-expanded="true" aria-controls="desk-links"
        aria-activedescendant={items.length ? "desk-link-" + index : undefined}
        data-initial-focus aria-label={t("查找功能")} placeholder={t("搜索功能或设置")} value={filter} autoComplete="off"
        onChange={e => { setFilter(e.target.value); setIndex(0); }}
        onKeyDown={e => {
          if (e.nativeEvent.isComposing || e.nativeEvent.keyCode === 229 || !items.length) return;
          if (e.key === "Enter") { e.preventDefault(); onVisit(items[index][0]); }
          if (e.key === "ArrowUp" || e.key === "ArrowDown") {
            e.preventDefault();
            setIndex(i => (i + (e.key === "ArrowUp" ? -1 : 1) + items.length) % items.length);
          }
        }}/>
    </label>
    <div className="desk-list" ref={container} role="listbox" id="desk-links" aria-label={t("查找功能")}>
      {items.map(([id, title, detail], i) => <button key={id} id={"desk-link-" + i} type="button" data-jump={id}
        role="option" aria-selected={i === index} tabIndex={-1} onClick={() => onVisit(id)}>
        <span>{t(title)}<small>{t(detail)}</small></span>
        <ArrowRight size={15}/>
      </button>)}
    </div>
    {!items.length && <p role="status">{t("没有找到，换个关键词试试。")}</p>}
  </DeskDialog>;
}
