import "./Console.css";
import React, { useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import {
  AudioLines, BookHeart, CalendarDays, ChevronsUpDown, Home, Images, MessageCircle, Minus, RefreshCw, Search, Settings, Shirt, SlidersHorizontal, X,
} from "lucide-react";
import { language, roleDisplayName, t } from "../i18n";
import { LanguagePicker } from "../LanguagePicker";
import { forgetPictures, rememberFigure } from "../services/avatars";
import { chatLog } from "../services/chatLog";
import { forgetTheme, type KnownRole } from "../services/companion";
import { viewFor, type ConsolePage, type ConsoleView, type Jump, type SettingsSection, type Subject } from "../services/consoleView";
import type { Figure } from "../services/modelPortrait";
import { changeRoster, fetchRoster, type DeletedRole, type Roster } from "../services/studio";
import type { ToolNotice } from "../services/toolFeedback";
import type { ConfigFileItem, Live2DModelInfo, PetSettings } from "../types/pet";
import { Arrival } from "./Arrival";
import { Caption } from "./Caption";
import { CompanionHome } from "./CompanionHome";
import { DeleteRole, DeskDialog, RoleFace, RolePicker, SettingsFinder } from "./DeskDialogs";
import { DeskPage } from "./DeskPage";
import type { Drafts } from "./DiaryEntry";
import { FacePainter } from "./FacePainter";
import { GalleryPage } from "./GalleryPage";
import { useHost } from "./host";
import { MemoryCards } from "./MemoryCards";
import { SettingsPage } from "./SettingsPage";
import { StarDial } from "./StarDial";
import type { PreviewActions } from "./StudioPreview";
import { useFigure, type Companion } from "./useCompanion";
import { VoiceSettings } from "./VoiceSettings";
import { WatchCalendar } from "./WatchCalendar";

export type Leave = (next: () => void) => void;

interface GlassPanelProps {
  open: boolean;
  view: ConsoleView;
  onView: (view: ConsoleView) => void;
  companion: Companion;
  // Whoever the console is showing, even before the socket names her.
  shown: KnownRole;
  subject?: Subject;
  arriving?: KnownRole;
  onSwitchRole: (role: KnownRole) => Promise<string>;
  onCreateRole: () => void;
  onRepairRole: (id: string) => void;
  onDeleteRole: (role: KnownRole, heir?: KnownRole) => Promise<Roster>;
  // The studio asks for the same confirmation as the list of characters.
  deleteRef: React.MutableRefObject<((role: KnownRole) => void) | null>;
  onRosterChange: () => void;
  guardRef: React.MutableRefObject<Leave | null>;
  studioGuard: React.MutableRefObject<Leave | null>;
  studio: React.ReactNode;
  onRefreshCompanion: () => void;
  onOpenChat: () => void;
  busy: boolean;
  drafts: Map<string, string>;
  draftKey: string;
  onSend: (text: string) => Promise<boolean>;
  onInterrupt: () => void;
  // What her speech bubble is showing, and whether anyone can see it.
  speech: string;
  petHidden: boolean;
  notice: ToolNotice | null;
  performer: React.MutableRefObject<PreviewActions | null>;
  getFigure: () => Figure | undefined;
  fallbackReason?: "core" | "model";
  modelReady: boolean;
  connected: boolean;
  micOn: boolean;
  onToggleMic: () => void;
  watching: boolean;
  onToggleWatch: () => void;
  onOpenSetup?: () => void;
  onVoiceSetup?: () => void;
  onClose: () => void;
  settings: PetSettings;
  micStatus: string;
  onUpdateSettings: (next: PetSettings) => void;
  activeModel: Live2DModelInfo | null;
  liveTransform: { scale: number; x: number; y: number };
  configFiles: ConfigFileItem[];
  currentConfName: string;
  currentConfUid: string;
  galleryRevision: number;
  onSwitchCharacterConfig: (file: string) => void;
  onLiveTransformChange: (scale: number, x: number, y: number) => void;
  onResetPosition: () => void;
  onDefaultSaved: (place: { scale: number; x: number; y: number }) => void;
  models: Live2DModelInfo[];
  changingOutfit: boolean;
  onRefreshModels: () => Promise<void>;
  onChangeOutfit: (name: string) => Promise<boolean>;
  onTestExpression: (idx: number) => void;
  onTestMotion: (group: string) => void;
  onZoomImage: (url: string) => void;
}

const pages: { id: ConsolePage | "chat"; icon: typeof Home; label: string; hook: string; desktopOnly?: boolean }[] = [
  { id: "home", icon: Home, label: "陪伴", hook: "data-home-tab", desktopOnly: true },
  { id: "chat", icon: MessageCircle, label: "聊天", hook: "data-chat-tab", desktopOnly: true },
  { id: "studio", icon: Shirt, label: "角色工坊", hook: "data-studio-tab", desktopOnly: true },
  { id: "memory", icon: BookHeart, label: "记忆", hook: "data-memory-tab", desktopOnly: true },
  { id: "watch", icon: CalendarDays, label: "日记", hook: "data-watch-tab" },
  { id: "feed", icon: Images, label: "图库", hook: "data-feed-tab" },
  { id: "voice", icon: AudioLines, label: "声线", hook: "data-voice-tab" },
  { id: "skins", icon: SlidersHorizontal, label: "桌面外观", hook: "data-skins-tab" },
  { id: "settings", icon: Settings, label: "设置 & API", hook: "data-settings-tab" },
];
const repairable = "角色或立绘不可用，请在角色工坊检查。";
const reasonOf = (cause: unknown, fallback: string) => {
  const { message } = (cause ?? {}) as { message?: unknown };
  // A browser reports an unreachable service in English and without a reason.
  return typeof message === "string" && /[\u4e00-\u9fff]/.test(message) ? message : fallback;
};

export const GlassPanel: React.FC<GlassPanelProps> = ({
  open, view, onView, companion, shown, subject, arriving, onSwitchRole, onCreateRole, onRepairRole,
  onDeleteRole, deleteRef, onRosterChange, guardRef, studioGuard, studio, onRefreshCompanion, onOpenChat, busy, drafts, draftKey, onSend, onInterrupt, speech, petHidden, notice, performer, getFigure, fallbackReason, modelReady, connected, micOn, onToggleMic, watching, onToggleWatch,
  onOpenSetup, onVoiceSetup, onClose, settings, micStatus, onUpdateSettings, activeModel, liveTransform, configFiles,
  currentConfName, currentConfUid, galleryRevision, onSwitchCharacterConfig, onLiveTransformChange, onResetPosition, onDefaultSaved,
  models, changingOutfit, onRefreshModels, onChangeOutfit, onTestExpression, onTestMotion, onZoomImage,
}) => {
  const preview = Boolean(window.petApi?.previewMode || window.petApi?.localPort);
  const page = !preview && (view.page === "home" || view.page === "studio" || view.page === "memory") ? "watch" : view.page;
  const section = view.section;
  const [overlay, setOverlay] = useState<"find" | "roles">();
  const [faces, setFaces] = useState(false);
  const [leave, setLeave] = useState<{run: () => void}>();
  const [refused, setRefused] = useState<{role: KnownRole; reason: string; deleting?: boolean}>();
  const [removing, setRemoving] = useState<{role: KnownRole; forever?: boolean}>();
  const [roster, setRoster] = useState<Roster>();
  const [binOpen, setBinOpen] = useState(false);
  const host = useHost();
  // In a window of her own the console must not make the pet catch the mouse.
  const separate = host !== window;
  const hover = React.useCallback((on: boolean) => { if (!separate) window.petApi?.updateComponentHover("glass-panel-input", on); }, [separate]);
  const panel = useRef<HTMLDivElement>(null);
  const takeFigure = useRef(getFigure);
  takeFigure.current = getFigure;
  const [picture, setPicture] = useState<{key: string; figure: Figure}>();
  const artKey = JSON.stringify([currentConfUid, activeModel?.name, activeModel?.url, fallbackReason]);
  const kept = useFigure(currentConfUid, activeModel?.name);
  const fresh = picture?.key === artKey && modelReady ? picture.figure : undefined;
  const roleName = shown.name ? roleDisplayName(shown.id, shown.name) : roleDisplayName(currentConfUid, currentConfName);
  const [enrolling, setEnrolling] = useState(false);
  const [registered, setRegistered] = useState<boolean>();
  const diary = useRef<Drafts>(new Map());
  const [backgroundRefresh, setBackgroundRefresh] = useState(0);
  const [connectionRevision, setConnectionRevision] = useState(0);
  const [toast, setToast] = useState<{ text: string; undo?: () => void }>();
  const flashToast = React.useCallback((text: string, undo?: () => void) => {
    const next = { text, undo };
    setToast(next);
    window.setTimeout(() => setToast(cur => cur === next ? undefined : cur), undo ? 9000 : 3200);
  }, []);

  // Every way out of a page asks here first: tabs, search, the switcher, the
  // tray and Escape. The studio keeps its own drafts, so it answers for itself.
  const guard = React.useCallback<Leave>(run => {
    if (arriving || leave) return;
    if (page === "studio") { (studioGuard.current ?? (next => next()))(run); return; }
    if (enrolling || panel.current?.querySelector("[data-writing=true]")) {
      flashToast(t("请先完成当前操作。")); return;
    }
    if (panel.current?.querySelector("[data-unsaved=true]")) { setLeave({run}); return; }
    run();
  }, [arriving, leave, page, studioGuard, enrolling, flashToast]);
  useLayoutEffect(() => {
    if (!open) return;
    guardRef.current = guard;
    return () => { guardRef.current = null; };
  }, [open, guard, guardRef]);

  const show = (next: ConsoleView) => {
    if (next.page === page && (page === "settings" ? next.section === section : page !== "home" || next.chat === view.chat)) return;
    guard(() => { setToast(last => last?.undo ? last : undefined); onView(next); });
  };
  const setChat = React.useCallback((chat: boolean) => onView({ page: "home", section, chat }), [onView, section]);

  // Whoever speaks first, by keyboard or by voice, turns the home page into
  // the conversation. Anywhere else a dot on the way home is enough.
  const talk = useSyncExternalStore(chatLog.subscribe, () => chatLog.entries(currentConfUid));
  const heard = talk.at(-1)?.id ?? 0;
  const seen = useRef(heard);
  const [unread, setUnread] = useState(false);
  const chatting = open && page === "home" && view.chat;
  useEffect(() => {
    if (!open) { seen.current = heard; setUnread(false); return; }
    if (heard > seen.current) {
      if (page === "home" && !view.chat) setChat(true);
      else if (page !== "home") setUnread(true);
    }
    seen.current = heard;
    if (chatting) setUnread(false);
  }, [open, heard, page, view.chat, chatting, setChat]);
  const jump = (id: Jump) => { setOverlay(undefined); show(viewFor(id, view)); };
  const switchTo = (role: KnownRole) => {
    setOverlay(undefined);
    if (!role.id || !currentConfUid || role.id === currentConfUid && !subject) return;
    guard(() => {
      setRefused(undefined);
      void onSwitchRole(role).then(reason => { if (reason) setRefused({ role, reason }); });
    });
  };
  const create = () => { setOverlay(undefined); guard(onCreateRole); };

  // Deleting only takes someone off the list. Everything of hers waits in the
  // same drawer until her days run out, or until she is erased on purpose.
  const base = settings.backendHttpUrl;
  const present = useRef(currentConfUid);
  present.current = currentConfUid;
  const heir = companion.summary.roles.find(role => role.id === roster?.owner) as KnownRole | undefined;
  const refreshRoster = () => { onRefreshCompanion(); onRosterChange(); };
  const askDelete = (role: KnownRole, inStudio = false) => {
    const ask = () => setRemoving({ role });
    // The open page belongs to whoever is here and may hold something unsaved.
    if (role.id === currentConfUid && !inStudio) guard(ask); else ask();
  };
  useLayoutEffect(() => {
    deleteRef.current = role => askDelete(role, true);
    return () => { deleteRef.current = null; };
  });
  async function restore(role: DeletedRole) {
    if (!present.current) return;
    try {
      const next = await changeRoster(base, "restore", role.id, present.current);
      setRoster(next);
      refreshRoster();
      flashToast(t("已恢复「{0}」", next.name ?? role.name));
    } catch (cause) { flashToast(t(reasonOf(cause, "没能恢复角色，请稍后再试。"))); }
  }
  // With the drawer open she is seen moving to its lower end, ready to be restored.
  function announce(role: KnownRole, next: Roster) {
    const gone = next.deleted.find(item => item.id === role.id);
    flashToast(t("已删除「{0}」", role.name), gone && (() => { setToast(undefined); void restore(gone); }));
  }
  async function remove(): Promise<string> {
    const { role, forever } = removing!;
    const failed = forever ? "没能清除，请稍后再试。" : "没能删除角色，请稍后再试。";
    if (role.id === currentConfUid) {
      // The original character takes over. That scene fills the window by itself.
      setRemoving(undefined); setOverlay(undefined); setRefused(undefined);
      try {
        const next = await onDeleteRole(role, heir);
        setRoster(next);
        onRosterChange();
        announce(role, next);
      } catch (cause) { setRefused({ role, reason: reasonOf(cause, failed), deleting: true }); }
      return "";
    }
    try {
      const next = forever ? await changeRoster(base, "erase", role.id, currentConfUid) : await onDeleteRole(role);
      setRoster(next);
      setRemoving(undefined);
      if (forever) { forgetPictures(role.id); forgetTheme(role.id); }
      else {
        refreshRoster();
        if (overlay === "roles") setBinOpen(true); else announce(role, next);
      }
      return "";
    } catch (cause) { return reasonOf(cause, failed); }
  }
  useEffect(() => {
    if (overlay !== "roles") setBinOpen(false);
    if (!(overlay === "roles" || removing) || !currentConfUid) return;
    let live = true;
    // An older service knows nothing about deleting. Then nobody offers it.
    void fetchRoster(base).then(next => { if (live) setRoster(next); }).catch(() => { if (live) setRoster(undefined); });
    return () => { live = false; };
  }, [overlay === "roles" || !!removing, currentConfUid, base]);

  useEffect(() => {
    if (!open) { setOverlay(undefined); setLeave(undefined); setRefused(undefined); setRemoving(undefined); setFaces(false); return; }
    const shortcut = (e: KeyboardEvent) => {
      if (!e.isComposing && e.ctrlKey && e.key.toLowerCase() === "k" && !e.altKey &&
          !host.document.querySelector("dialog[open],.cs-cover") && !arriving) {
        e.preventDefault(); setOverlay("find");
      }
    };
    host.addEventListener("keydown", shortcut);
    return () => host.removeEventListener("keydown", shortcut);
  }, [open, arriving, host]);
  useEffect(() => {
    if (!open || !preview || !modelReady || !currentConfUid || fresh) return;
    let timer = 0;
    const frame = window.requestAnimationFrame(() => {
      timer = window.setTimeout(() => {
        const drawn = takeFigure.current();
        if (!drawn) return;
        setPicture({key:artKey, figure:drawn});
        if (!fallbackReason) void rememberFigure(currentConfUid, drawn, activeModel?.name ?? "").catch(() => {});
      }, 0);
    });
    return () => { window.cancelAnimationFrame(frame); window.clearTimeout(timer); };
  }, [open, preview, modelReady, currentConfUid, artKey, fresh]);
  // Editors are keyed by character below. These dialogs are about leaving or
  // failing to reach someone, so they cannot outlive the change either.
  useEffect(() => { setLeave(undefined); setOverlay(undefined); setRemoving(undefined); }, [currentConfUid]);
  const settingsKey = JSON.stringify([settings.backendHttpUrl, currentConfUid, currentConfName, connectionRevision]);
  const expectedRoleId = preview ? currentConfUid : undefined;
  const roleChanged = React.useCallback(() => {
    flashToast(t("当前角色已切换，请核对新角色的设置。"));
    setConnectionRevision(n => n + 1);
    setBackgroundRefresh(n => n + 1);
  }, [flashToast]);

  useEffect(() => {
    hover(open);
    if (open && page === "skins") void onRefreshModels().catch(() => flashToast(t("未能刷新外观列表。")));
    return () => hover(false);
  }, [open, page, hover]);
  useEffect(() => {
    if (!open || page !== "settings" || section !== "audio") setEnrolling(false);
  }, [open, page, section]);
  const uiLanguage = language();
  useEffect(() => { setToast(undefined); }, [uiLanguage]);

  // Between two characters nobody is connected. Keep the page as it was until
  // the next one is here, so the old one does not vanish before she is covered.
  const body = useRef<React.ReactNode>(null);
  if (!open) { body.current = null; return null; }

  const refresh = () => guard(() => {
    if (page === "skins") void onRefreshModels().catch(() => flashToast(t("未能刷新外观列表。")));
    if (page === "settings") setConnectionRevision(n => n + 1);
    onRefreshCompanion();
    setBackgroundRefresh(n => n + 1);
  });
  const title = pages.find(item => item.id === page)!.label;
  const here = page === "home" && view.chat ? "chat" : page;
  if (!body.current || !arriving || currentConfUid) body.current = <div className="panel-body" key={page}>
        {page === "studio" && studio}
        {page === "home" && <CompanionHome companion={companion} role={currentConfUid || shown.id} name={roleName}
          base={settings.backendHttpUrl} model={activeModel} figure={fresh ?? kept} fallback={fallbackReason} connected={connected && !!currentConfUid} micOn={micOn} watching={watching}
          chat={view.chat} busy={busy} drafts={drafts} draftKey={draftKey} performer={performer} onSend={onSend} onInterrupt={onInterrupt} onChat={setChat} onZoom={onZoomImage}
          onToggleMic={onToggleMic} onToggleWatch={onToggleWatch} onPopOut={onOpenChat} onStudio={() => jump("studio")}
          onRefresh={onRefreshCompanion} onModels={() => jump("model")} onLanguage={() => jump("language")} onVoice={() => jump("voice")}
          onThemeIssue={() => flashToast(t("本次已换色，暂时无法保存偏好。"))}/>}
        {page === "memory" && <MemoryCards base={settings.backendHttpUrl} key={settingsKey} roleId={currentConfUid}
          onDiary={() => jump("watch")}/>}
        {page === "watch" && <WatchCalendar drafts={diary.current} key={"diary-" + settingsKey} base={settings.backendHttpUrl}/>}
        {page === "voice" && <VoiceSettings key={"voice-" + settingsKey + ":" + backgroundRefresh}
          expectedRoleId={expectedRoleId} onRoleChanged={roleChanged} base={settings.backendHttpUrl}
          onOpenLanguage={() => jump("language")} volume={settings.volume}/>}
        {page === "skins" && <DeskPage base={settings.backendHttpUrl} preview={preview} activeModel={activeModel} models={models}
          modelReady={modelReady} fallback={fallbackReason} place={liveTransform} changingOutfit={changingOutfit} settings={settings}
          configFiles={configFiles} currentConfName={currentConfName} getFigure={getFigure} onPlace={onLiveTransformChange}
          onReset={onResetPosition} onDefaultSaved={onDefaultSaved} onUpdateSettings={onUpdateSettings} onChangeOutfit={onChangeOutfit}
          onSwitchCharacterConfig={onSwitchCharacterConfig} onTestExpression={onTestExpression} onTestMotion={onTestMotion}
          onStudio={preview ? () => jump("studio") : undefined} onToast={flashToast}/>}
        {page === "feed" && <GalleryPage key={settingsKey} base={settings.backendHttpUrl} roleId={expectedRoleId}
          refresh={backgroundRefresh + galleryRevision} onZoom={onZoomImage}/>}
        {page === "settings" && <SettingsPage section={section} onSection={(id: SettingsSection) => jump(id)} base={settings.backendHttpUrl}
          preview={preview} settingsKey={settingsKey} refresh={backgroundRefresh} roleId={expectedRoleId} roleName={roleName}
          connected={connected} watching={watching} onToggleWatch={onToggleWatch} micOn={micOn} micStatus={micStatus} onToggleMic={onToggleMic}
          settings={settings} onUpdateSettings={onUpdateSettings} enrolling={enrolling} onEnrolling={setEnrolling}
          registered={registered} onRegistered={setRegistered} onVoiceSetup={onVoiceSetup ? () => guard(onVoiceSetup) : undefined}
          onOpenSetup={onOpenSetup ? () => guard(onOpenSetup) : undefined} onOpenVoice={() => jump("voice")}
          onApplied={() => { onRefreshCompanion(); setBackgroundRefresh(n => n + 1); }} onRoleChanged={roleChanged}/>}
      </div>;
  return (
    <div role="dialog" ref={panel} aria-label={t("极其猫控制台")} className="glass-panel console-shell" data-page={page} lang={language()}
      onMouseEnter={() => hover(true)} onMouseLeave={() => hover(false)}>
      <div className="console-rail">
        <div className="panel-title">
          <svg width="22" height="22" viewBox="0 0 32 32" aria-hidden="true">
            <path fill="currentColor" d="M14 3C16 13 17 15 27 17C17 19 16 21 14 31C12 21 11 19 1 17C11 15 12 13 14 3Z"/>
            <path className="brand-spark" d="M26 0Q27 5 32 6Q27 7 26 12Q25 7 20 6Q25 5 26 0Z"/>
          </svg>
          <strong>{t("极其猫")}</strong>
        </div>
        {preview && <RoleCard role={arriving ?? subject ?? shown} kind={arriving ? "arriving" : subject?.kind ?? "here"} connected={connected}
          model={companion.summary.state === "ready" ? companion.summary.model : companion.summary.state === "missing" ? t("未设置模型") : ""}
          onOpen={() => { setRefused(undefined); setOverlay("roles"); setFaces(true); }}/>}
        <div role="navigation" aria-label={t("控制台页面")} className="panel-tabs">
          {pages.filter(item => preview || !item.desktopOnly).map(({ id, icon: Icon, label, hook }) =>
            <button key={id} type="button" {...{ [hook]: "" }} className={(id === "studio" ? "studio-entry " : "") + (here === id ? "active" : "")}
              aria-current={here === id ? "page" : undefined} title={t(label)}
              onClick={() => show(id === "settings" ? { ...view, page: id, section: "model" } : viewFor(id, view))}>
              <Icon size={18}/><span>{t(label)}</span>{id === "chat" && unread && <i className="nav-dot" data-unread aria-label={t("有新消息")}/>}
            </button>)}
        </div>
      </div>
      <div className="panel-header">
        {page !== "home" && <h1>{t(title)}</h1>}
        <div className="console-actions">
          <button data-find-action className="desk-find" type="button" title={t("查找功能") + " (Ctrl+K)"}
            aria-label={t("查找功能")} onClick={() => setOverlay("find")}>
            <Search size={15}/><span>{t("查找功能")}</span><kbd>Ctrl K</kbd>
          </button>
          <LanguagePicker compact />
          {page !== "studio" && page !== "watch" && page !== "memory" && <button className="panel-icon-btn" onClick={refresh}
            title={t("刷新")} aria-label={t("刷新")}><RefreshCw size={16}/></button>}
          {separate && <button className="panel-icon-btn" type="button" data-minimize onClick={() => window.petApi?.consoleWindow?.minimize()}
            title={t("最小化")} aria-label={t("最小化")}><Minus size={19}/></button>}
          <button className="panel-icon-btn" onClick={() => guard(onClose)} title={t("关闭")} aria-label={t("关闭控制台")}><X size={19}/></button>
        </div>
      </div>

      {page !== "home" && page !== "studio" && <div className="page-stars" aria-hidden="true"><StarDial role={shown.id} clock={false}/></div>}
      {body.current}
      <Arrival role={arriving} currentId={currentConfUid} currentFigure={fresh ?? kept}
        chat={page === "home" && view.chat}/>
      {petHidden && !arriving && !toast && (!chatting || notice?.status === "error") && <Caption text={chatting ? "" : speech} notice={notice}/>}
      {faces && connected && !!currentConfUid && !arriving && <FacePainter base={settings.backendHttpUrl}
        ids={companion.summary.roles.filter(role => role.id !== currentConfUid).map(role => role.id).join("\n")}/>}
      {toast && <div className="panel-toast" role="status">{toast.text}
        {toast.undo && <button type="button" data-undo onClick={toast.undo}>{t("撤销")}</button>}</div>}

      {overlay === "find" && <SettingsFinder studio={preview} onVisit={jump} onClose={() => setOverlay(undefined)}/>}
      {overlay === "roles" && <RolePicker active={subject ? "" : currentConfUid} roles={companion.summary.roles}
        roster={roster} binOpen={binOpen} onDelete={askDelete} onRestore={restore} onErase={role => setRemoving({ role, forever: true })}
        onClose={() => setOverlay(undefined)} onSwitch={switchTo} onCreate={create}/>}
      {removing && <DeleteRole key={removing.role.id + (removing.forever ? "!" : "")} name={removing.role.name} forever={removing.forever} days={roster?.keep_days ?? 30}
        heir={removing.role.id === currentConfUid && heir ? roleDisplayName(heir.id, heir.name) : undefined} onDelete={remove} onClose={() => setRemoving(undefined)}/>}
      {leave && <DeskDialog title={t("放弃未保存的修改？")} onClose={() => setLeave(undefined)} warning>
        <p>{t("离开后，这一页还没保存的修改会丢失。")}</p>
        <div className="desk-confirm">
          <button data-initial-focus type="button" className="ghost-btn" onClick={() => setLeave(undefined)}>{t("继续编辑")}</button>
          <button type="button" data-discard className="primary-btn" onClick={() => {
            setLeave(undefined); leave.run();
          }}>{t("放弃修改")}</button>
        </div>
      </DeskDialog>}
      {refused && <DeskDialog title={t(refused.deleting ? "没能删除「{0}」" : "无法切换到 {0}", roleDisplayName(refused.role.id, refused.role.name))} onClose={() => setRefused(undefined)} warning>
        <p role="alert">{t(refused.deleting ? refused.reason : refused.reason === repairable ? "立绘或设定不完整，请先在角色工坊补全。" : "角色切换失败，请刷新后重试。")}</p>
        <div className="desk-confirm">
          <button data-initial-focus type="button" className="ghost-btn" onClick={() => setRefused(undefined)}>{t("知道了")}</button>
          {refused.reason === repairable && !refused.deleting && <button type="button" data-repair-role className="primary-btn" onClick={() => {
            const { id } = refused.role;
            setRefused(undefined);
            guard(() => onRepairRole(id));
          }}>{t("打开工坊")}</button>}
        </div>
      </DeskDialog>}
    </div>
  );
};

function RoleCard({ role, kind, connected, model, onOpen }: {
  role: KnownRole; kind: "here" | "arriving" | "draft" | "away"; connected: boolean; model: string; onOpen: () => void;
}) {
  const status = kind === "arriving" ? "切换中…" : kind === "draft" ? "未保存" : kind === "away" ? "未启用" : connected ? "" : "正在连接…";
  const label = roleDisplayName(role.id, role.name);
  const name = label || t(kind === "draft" ? "新角色" : "正在连接…");
  return <button type="button" className="role-card" data-role-picker data-kind={kind} data-online={connected || undefined}
    disabled={kind === "arriving" || !connected} onClick={onOpen} title={t("切换角色") + (model ? " · " + model : "")} aria-label={t("切换角色") + " · " + name} aria-haspopup="dialog">
    <RoleFace id={role.id} name={label}/>
    <span><bdi>{name}</bdi><small><span>{status ? t(status) : model || t("当前")}</span></small></span>
    <ChevronsUpDown size={15} aria-hidden="true"/>
  </button>;
}
