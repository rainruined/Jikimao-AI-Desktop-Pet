import "./Console.css";
import "./PanelLocale.css";
import { language, t } from "../i18n";
import { LanguagePicker } from "../LanguagePicker";
import { ConversationSettings } from "./ConversationSettings";
import { MusicDanceSettings } from "./MusicDanceSettings";
import { groupOutfits, outfitFor, outfitLabel, outfitMenuTitle } from "../services/outfits";
import { starFaces, starMotions } from "../services/starCat";
import React, { useEffect, useRef, useState } from "react";
import {
  AudioLines,
  CalendarDays,
  Check,
  Shirt,
  Cat, SlidersHorizontal,
  Image as ImageIcon,
  MessageSquare,
  RefreshCw,
  Save,
  ShieldAlert,
  Settings,
  X,
} from "lucide-react";
import type {
  ChatMessageItem,
  ConfigFileItem,
  GalleryImageItem,
  Live2DModelInfo,
  LLMConfigInfo,
  PetSettings,
} from "../types/pet";
import {
  fetchGallery,
  fetchLLMConfig,
  fetchLocalModels,
  fetchRecentMessages,
  saveModelTransform,
  updateLLMConfig,
} from "../services/api";
import { generatedImageUrl } from "../services/toolFeedback";
import { BackgroundSettings } from "./BackgroundSettings";
import { ToolSettings } from "./ToolSettings";
import { VoiceSettings } from "./VoiceSettings";
import { VoiceEnrollment } from "./VoiceEnrollment";
import { WatchCalendar } from "./WatchCalendar";
import { OwnerSettings } from "./OwnerSettings";
import { awaitSetup, SetupTimeout } from "../services/welcomeSetup";

import {
  changeDestination, connectionKind, editConnection, localAddressError, localPresets,
  matchesKey, modelPayload, validateModelSettings, type ModelDraft,
} from "../services/modelConnection";

interface GlassPanelProps {
  open: boolean;
  onOpenSetup?: () => void;
  onVoiceSetup?: () => void;
  onClose: () => void;
  onOpenStudio: () => void;
  onLeaveStudio: (next: () => void) => void;
  studio: React.ReactNode;
  settings: PetSettings;
  micStatus: string;
  onUpdateSettings: (next: PetSettings) => void;
  activeModel: Live2DModelInfo | null;
  liveTransform: { scale: number; x: number; y: number };
  configFiles: ConfigFileItem[];
  currentConfName: string;
  galleryRevision: number;
  onSwitchCharacterConfig: (file: string) => void;
  onLiveTransformChange: (scale: number, x: number, y: number) => void;
  onResetPosition: () => void;
  models: Live2DModelInfo[];
  changingOutfit: boolean;
  onRefreshModels: () => Promise<void>;
  onChangeOutfit: (name: string) => Promise<boolean>;
  onTestExpression: (idx: number) => void;
  onTestMotion: (group: string) => void;
  onZoomImage: (url: string) => void;
}

type TabKey = "skins" | "feed" | "watch" | "settings" | "voice";

// Imported names and custom labels belong to the user, even when the text
// happens to match a translation key.
function builtInLabel(model: Live2DModelInfo | null | undefined, text: string) {
  return model && !model.imported && (model.name === "StarCat_Reactions" || model.name === "jikimao" ||
    (model.name === "jikimao_orbit" && model.url === "builtin:orbit")) ? t(text) : text;
}

export const GlassPanel: React.FC<GlassPanelProps> = ({
  open,
  onOpenSetup,
  onVoiceSetup,
  onClose,
  onOpenStudio, onLeaveStudio, studio,
  settings,
  micStatus,
  onUpdateSettings,
  activeModel,
  liveTransform,
  configFiles,
  currentConfName,
  galleryRevision,
  onSwitchCharacterConfig,
  onLiveTransformChange,
  onResetPosition,
  models,
  changingOutfit,
  onRefreshModels,
  onChangeOutfit,
  onTestExpression,
  onTestMotion,
  onZoomImage,
}) => {
  const [page, setPage] = useState<TabKey>(window.petApi?.localPort ? "settings" : "watch");
  const drafts = useRef<import("./DiaryEntry").Drafts>(new Map());
  const tab = studio ? "studio" : page;
  const setTab = (key: TabKey) => {
    if (studio) onLeaveStudio(() => setPage(key));
    else setPage(key);
  };
  const dismiss = () => { if (studio) onLeaveStudio(onClose); else onClose(); };
  const [enrolling, setEnrolling] = useState(false);
  const preview = Boolean(window.petApi?.previewMode);
  const [backgroundRefresh, setBackgroundRefresh] = useState(0);
  const [gallery, setGallery] = useState<GalleryImageItem[]>([]);
  const [galleryError, setGalleryError] = useState(false);
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [connectionRevision, setConnectionRevision] = useState(0);
  const [toast, setToast] = useState<string>("");
  const flashToast = (msg: string) => {
    setToast(msg);
    window.setTimeout(() => setToast((cur) => (cur === msg ? "" : cur)), 2400);
  };

  useEffect(() => {
    window.petApi?.updateComponentHover("glass-panel-input", open);
    if (open && tab === "skins") void onRefreshModels().catch(() => flashToast(t("未能刷新外观列表。")));
    return () => { window.petApi?.updateComponentHover("glass-panel-input", false); };
  }, [open, tab]);

  useEffect(() => {
    if (!open || tab !== "settings") {
      setEnrolling(false);
    }
    if (!open || tab !== "feed") return;
    // Ignore delayed requests from an earlier role, panel or image revision.
    let active = true;
    const base = settings.backendHttpUrl;
    void fetchGallery(base).then((items) => {
      if (!active) return;
      const trusted = items.flatMap((img) => {
        const url = generatedImageUrl(base, img?.url, img?.name);
        return url ? [{ ...img, url }] : [];
      });
      setGallery(trusted);
      setGalleryError(false);
    }).catch(() => {
      if (active) { setGallery([]); setGalleryError(true); }
    });
    void fetchRecentMessages(base).then((items) => {
      if (active) setMessages(items);
    }).catch(() => { if (active) setMessages([]); });
    return () => { active = false; };
  }, [open, tab, currentConfName, settings.backendHttpUrl, backgroundRefresh, galleryRevision]);

  useEffect(() => {
    setGallery([]);
    setGalleryError(false);
    setMessages([]);
  }, [currentConfName, settings.backendHttpUrl]);

  if (!open) return null;

  const activeModelRecord =
    models.find((m) => m.name === activeModel?.name) || activeModel || models[0] || null;
  const { menus, singles } = groupOutfits(models, activeModel?.name);
  const expressions = activeModelRecord?.expressions || [];
  const star = activeModelRecord?.reactionProfile === "starcat";

  const handleSaveTransform = async () => {
    if (!activeModel?.name) return;
    try {
      await saveModelTransform(settings.backendHttpUrl, {
        name: activeModel.name,
        kScale: liveTransform.scale,
        initialXshift: liveTransform.x,
        initialYshift: liveTransform.y,
      });
      flashToast(t("已保存这套衣服的大小和位置"));
    } catch {
      flashToast(t("保存失败，请检查后端连接"));
    }
  };

  const handleSelectSkin = async (name: string) => {
    const model = models.find(m => m.name === name);
    if (!model) return;
    try {
      if (!await onChangeOutfit(name)) return;
      const outfit = outfitFor(model);
      const itemLabel = outfit ? builtInLabel(model, outfit.label) : outfitLabel(model);
      const label = outfit && menus.length > 1 && outfit.group !== "jikimao"
        ? outfit.title + " · " + itemLabel
        : itemLabel;
      flashToast(t("已换上 {0}", label));
    } catch {
      flashToast(t("换装失败，请稍后再试"));
    }
  };

  return (
    <div role="dialog" aria-label={t("极其猫控制台")} className="glass-panel console-shell" data-page={tab} lang={language()}
      onMouseEnter={() => window.petApi?.updateComponentHover("glass-panel-input", true)}
      onMouseLeave={() => window.petApi?.updateComponentHover("glass-panel-input", false)}>
      <div className="panel-header">
        <div className="panel-title">
          <Cat size={20} /><strong>{t("极其猫")}</strong>{language() === "zh" && <span>Gemini Chan</span>}
        </div>
        <div className="console-actions">
          <LanguagePicker compact />
          <div className="panel-header-actions">
            {tab !== "studio" && tab !== "watch" && <button className="panel-icon-btn" onClick={() => {
              if (tab === "skins") void onRefreshModels().catch(() => flashToast(t("未能刷新外观列表。")));
              if (tab === "settings") setConnectionRevision(n => n + 1);
              setBackgroundRefresh(n => n + 1);
            }} title={t("刷新")} aria-label={t("刷新")}><RefreshCw size={15} /></button>}
            <button className="panel-icon-btn" onClick={dismiss} title={t("关闭")} aria-label={t("关闭控制台")}><X size={18}/></button>
          </div>
        </div>
      </div>
      <div role="navigation" aria-label={t("控制台页面")} className="panel-tabs">
        {preview && <button className={"studio-entry " + (studio ? "active" : "")}
          onClick={() => { if (!studio) onOpenStudio(); }} title={t("角色工坊")}>
          <Shirt size={18}/><span>{t("角色工坊")}</span>
        </button>}
        <button data-watch-tab className={tab === "watch" ? "active" : ""} onClick={() => setTab("watch")} title={t("日记")}>
          <CalendarDays size={18}/><span>{t("日记")}</span>
        </button>
        <button className={tab === "feed" ? "active" : ""} onClick={() => setTab("feed")} title={t("对话图廊")}>
          <MessageSquare size={18}/><span>{t("对话图廊")}</span>
        </button>
        <button className={tab === "skins" ? "active" : ""} onClick={() => setTab("skins")} title={t("桌面外观")}>
          <SlidersHorizontal size={18}/><span>{t("桌面外观")}</span>
        </button>
        <button data-voice-tab className={tab === "voice" ? "active" : ""} onClick={() => setTab("voice")} title={t("声线")}>
          <AudioLines size={18}/><span>{t("声线")}</span>
        </button>
        <button data-settings-tab className={tab === "settings" ? "active" : ""} onClick={() => setTab("settings")} title={t("设置 & API")}>
          <Settings size={18}/><span>{t("设置 & API")}</span>
        </button>
      </div>
      {toast && <div className="panel-toast">{toast}</div>}

      <div className="panel-body" key={tab}>
        {studio}
        {!studio && tab !== "watch" && <h2 className="console-page-title">{tab === "settings" ? t("设置 & API") : tab === "feed" ? t("对话图廊") : tab === "voice" ? t("声线") : t("桌面外观")}</h2>}
        {tab === "watch" && <WatchCalendar drafts={drafts.current} key={currentConfName + settings.backendHttpUrl} base={settings.backendHttpUrl} />}
        {tab === "voice" && <VoiceSettings key={"voice-" + settings.backendHttpUrl}
          base={settings.backendHttpUrl} volume={settings.volume} />}
        {tab === "skins" && (
          <div className="panel-section-stack">
            <MusicDanceSettings settings={settings} onUpdateSettings={onUpdateSettings}/>
            {!preview && menus.map(menu => {
              const title = outfitMenuTitle(menu, menus.length, t("切换外观"));
              return (
              <div className="panel-card outfit-card" key={menu.group} role="group" aria-label={title}>
                <div className="outfit-title"><Shirt size={15} />{title}</div>
                <div className="outfit-choices">
                  {menu.items.map(item => (
                    <button
                      key={item.name}
                      className="outfit-choice"
                      aria-pressed={item.checked}
                      disabled={changingOutfit}
                      onClick={() => void handleSelectSkin(item.name)}
                    >
                      {item.checked && <Check size={14} aria-hidden="true" />}
                      {builtInLabel(models.find(model => model.name === item.name), item.label)}
                    </button>
                  ))}
                </div>
              </div>
              );
            })}

            {!preview && singles.length > 0 && (
              <details className="other-skins" open={!menus.length || singles.some(m => m.name === activeModel?.name)}>
                <summary>{menus.length ? t("其他立绘") : t("Live2D 立绘")}</summary>
                <div className="skin-list">
                  {singles.map(m => (
                    <button key={m.name}
                      className={`skin-item ${m.name === activeModel?.name ? "active" : ""}`}
                      aria-pressed={m.name === activeModel?.name}
                      disabled={changingOutfit}
                      onClick={() => void handleSelectSkin(m.name)}
                    >
                      <div className="skin-name">{builtInLabel(m, outfitLabel(m))}</div>
                      {m.description && <div className="skin-desc">{m.description}</div>}
                    </button>
                  ))}
                </div>
              </details>
            )}

            {configFiles.length > 0 && (
              <div className="panel-card">
                <div className="card-label">{t("角色人设配置（当前：{0}）", currentConfName || t("默认"))}</div>
                <div className="chip-grid">
                  {configFiles.map((cfg) => {
                    const isActive = cfg.name === currentConfName || cfg.filename === currentConfName;
                    return (
                      <button
                        key={cfg.filename}
                        className={`chip-btn ${isActive ? "active" : ""}`}
                        onClick={() => {
                          onSwitchCharacterConfig(cfg.filename);
                          flashToast(t("正在切换角色：{0}", cfg.name || cfg.filename));
                        }}
                      >
                        {cfg.name || cfg.filename.replace(/\.ya?ml$/i, "")}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            <div className="panel-card">
              <div className="card-label">{t("大小与位置调节")}</div>
              <label className="slider-row">
                <span>{t("缩放 ({0})", liveTransform.scale.toFixed(2))}</span>
                <input
                  type="range"
                  min={0.1}
                  max={0.8}
                  step={0.01}
                  value={liveTransform.scale}
                  onChange={(e) =>
                    onLiveTransformChange(Number(e.target.value), liveTransform.x, liveTransform.y)
                  }
                />
              </label>
              <label className="slider-row">
                <span>{t("水平 ({0})", Math.round(liveTransform.x))}</span>
                <input
                  type="range"
                  min={-900}
                  max={900}
                  step={10}
                  value={liveTransform.x}
                  onChange={(e) =>
                    onLiveTransformChange(liveTransform.scale, Number(e.target.value), liveTransform.y)
                  }
                />
              </label>
              <label className="slider-row">
                <span>{t("垂直 ({0})", Math.round(liveTransform.y))}</span>
                <input
                  type="range"
                  min={-500}
                  max={500}
                  step={10}
                  value={liveTransform.y}
                  onChange={(e) =>
                    onLiveTransformChange(liveTransform.scale, liveTransform.x, Number(e.target.value))
                  }
                />
              </label>
              <div className="btn-row">
                <button className="primary-btn" onClick={() => void handleSaveTransform()}>
                  <Save size={13} />
                  <span>{t("保存为默认")}</span>
                </button>
                <button className="ghost-btn" onClick={onResetPosition}>
                  {t("重置位置")}
                </button>
              </div>
            </div>

            {expressions.length > 0 && (
              <div className="panel-card">
                <div className="card-label">{t("表情 & 动作预览")}</div>
                <div className="chip-grid">
                  {expressions.map((ex) => (
                    <button
                      key={ex.index}
                      className="chip-btn"
                      onClick={() => onTestExpression(ex.index)}
                    >
                      {star && starFaces[ex.index] ? t(starFaces[ex.index]) : builtInLabel(activeModelRecord, ex.name)}
                    </button>
                  ))}
                </div>
                {star ? <>
                  <div className="skin-desc" style={{ margin: "10px 0 6px" }}>
                    {t("点手挥手，碰星星看星光律动，点裙摆整理衣服。连续摸头、戳脸也有不同反应。")}
                  </div>
                  <div className="chip-grid">
                    {Object.entries(starMotions).filter(([group]) => !activeModelRecord?.motionGroups || activeModelRecord.motionGroups.includes(group)).map(([group, label]) => (
                      <button key={group} className="chip-btn" onClick={() => onTestMotion(group)}>
                        {t(label)}
                      </button>
                    ))}
                  </div>
                </> : <div className="btn-row" style={{ marginTop: 8 }}>
                  <button className="ghost-btn" onClick={() => onTestMotion("TapHead")}>
                    {t("测试摸头动作")}
                  </button>
                  <button className="ghost-btn" onClick={() => onTestMotion("TapBody")}>
                    {t("测试戳身体动作")}
                  </button>
                </div>}
              </div>
            )}
          </div>
        )}

        {tab === "feed" && (
          <div className="panel-section-stack">
            <div className="panel-card">
              <div className="card-label">
                <ImageIcon size={13} style={{ marginRight: 5 }} />
                {t("她画过的图（{0}）", gallery.length)}
              </div>
              {gallery.length === 0 ? (
                <div className="empty-hint">{galleryError ? t("图廊暂时无法读取，请刷新。") : t("还没有画过图哦～")}</div>
              ) : (
                <div className="gallery-grid">
                  {gallery.map((img) => (
                    <img
                      key={img.name}
                      src={img.url}
                      alt={t("她画的图")}
                      title={t("点击查看大图")}
                      loading="lazy"
                      className="gallery-thumb"
                      onClick={() => onZoomImage(img.url)}
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="panel-card">
              <div className="card-label">{t("最近连续对话")}</div>
              <div className="chat-feed">
                {messages.length === 0 ? (
                  <div className="empty-hint">{t("暂无对话记录")}</div>
                ) : (
                  messages.slice(-30).map((m, idx) => (
                    <div key={idx} className={`feed-msg ${m.role}`}>
                      <div className="feed-role">{m.role === "human" ? t("你") : m.name || "jikimao"}</div>
                      <div className="feed-text">{m.content}</div>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}

        {tab === "settings" && (
          <div className="panel-section-stack">
            <ConnectionSettings
              key={settings.backendHttpUrl + ":" + connectionRevision}
              base={settings.backendHttpUrl}
              onOpenSetup={onOpenSetup}
              enrolling={enrolling}
              onApplied={() => setBackgroundRefresh(n => n + 1)}
            />

            <ConversationSettings base={settings.backendHttpUrl} />
            <OwnerSettings key={"owner-" + settings.backendHttpUrl} base={settings.backendHttpUrl} />
            <BackgroundSettings
              key={settings.backendHttpUrl}
              base={settings.backendHttpUrl}
              refresh={backgroundRefresh}
            />

            <ToolSettings key={"tools-" + settings.backendHttpUrl} base={settings.backendHttpUrl} />
            <button className="voice-link" disabled={enrolling} onClick={() => setTab("voice")}>
              <AudioLines size={16}/> {t("桌宠声线与试听")} <span>{t("选择音色 ›")}</span>
            </button>
            <VoiceEnrollment key={"voiceprint-" + settings.backendHttpUrl + (onVoiceSetup ? "-standby" : "")}
              base={settings.backendHttpUrl} disabled={false} onActive={setEnrolling} onVoiceSetup={onVoiceSetup} />

            <div className="panel-card">
              <div className="card-label">{t("界面与声音")}</div>
              <label className="toggle-row">
                <span>{t("显示右上角悬浮胶囊（隐藏后可右键猫猫操作）")}</span>
                <input
                  type="checkbox"
                  checked={settings.showFloatingPill}
                  onChange={(e) => {
                    const show = e.target.checked;
                    onUpdateSettings({ ...settings, showFloatingPill: show });
                    if (!show) {
                      window.petApi?.updateComponentHover("floating-pill", false);
                    }
                  }}
                />
              </label>
              <label className="slider-row">
                <span>{t("语音音量 ({0}%)", Math.round(settings.volume * 100))}</span>
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={settings.volume}
                  onChange={(e) => onUpdateSettings({ ...settings, volume: Number(e.target.value) })}
                />
              </label>
              <div className="skin-desc mic-optional" data-voice-optional>{t("声纹登记可选，未登记也能开麦。")}</div>
              {preview && <>
                <label className="toggle-row">
                  <span>{t("启动桌宠时自动开启麦克风")}</span>
                  <input type="checkbox" checked={settings.autoStartMic}
                    onChange={(e) => onUpdateSettings({ ...settings, autoStartMic: e.target.checked })} />
                </label>
                <label className="toggle-row">
                  <span>{t("麦克风只回应本人")}</span>
                  <input type="checkbox" checked={settings.ownerOnly}
                    onChange={(e) => onUpdateSettings({ ...settings, ownerOnly: e.target.checked })} />
                </label>
                <label className="field-row">
                  <span>{t("声纹门槛（只回应本人或一起看时）")}</span>
                  <select className="select-input" value={settings.voiceMargin}
                    onChange={(e) => onUpdateSettings({ ...settings, voiceMargin: Number(e.target.value) })}>
                    <option value={0}>{t("使用登记阈值")}</option>
                    <option value={0.05}>{t("稍严 · 提高 0.05")}</option>
                    <option value={0.1}>{t("严格 · 提高 0.10")}</option>
                  </select>
                </label>
                <div className="skin-desc">
                  {t("登记后生效。一起看时会比对桌面外放。门槛过高可能漏掉短句。")}
                  {micStatus && <div role="status">{t(micStatus)}</div>}
                </div>
              </>}
              <label className="slider-row">
                <span>{t("人声触发阈值（VAD） {0}%", settings.positiveSpeechThreshold)}</span>
                <input
                  type="range"
                  min={20}
                  max={90}
                  step={5}
                  value={settings.positiveSpeechThreshold}
                  onChange={(e) =>
                    onUpdateSettings({ ...settings, positiveSpeechThreshold: Number(e.target.value) })
                  }
                />
              </label>
              {!window.petApi?.localPort && <label className="field-row">
                <span>{t("后端 WebSocket 地址")}</span>
                <input
                  value={settings.backendWsUrl}
                  onChange={(e) =>
                    onUpdateSettings({
                      ...settings,
                      backendWsUrl: e.target.value,
                      backendHttpUrl: e.target.value
                        .replace(/^ws:/i, "http:")
                        .replace(/^wss:/i, "https:")
                        .replace(/\/client-ws\/?$/i, ""),
                    })
                  }
                />
              </label>}
            </div>
          </div>
        )}
      </div>
    </div>
  );
};

interface ConnectionProps {
  base: string;
  enrolling: boolean;
  onOpenSetup?: () => void;
  onApplied: () => void;
}

// Mount a new editor when the panel, backend or settings page changes.
// Only keep the typed key and any consent for the lifetime of this draft.
function ConnectionSettings({ base, enrolling, onOpenSetup, onApplied }: ConnectionProps) {
  const portable = Boolean(window.petApi?.localPort);
  const [current, setCurrent] = useState<LLMConfigInfo>();
  const [draft, setDraft] = useState<ModelDraft>();
  const [catalog, setCatalog] = useState<string[]>([]);
  const [hint, setHint] = useState("");
  const [problem, setProblem] = useState("");
  const [notice, setNotice] = useState("");
  const [applying, setApplying] = useState(false);
  const [reading, setReading] = useState(false);
  const lookup = useRef<AbortController | null>(null);
  const active = useRef(false);

  function showConfig(config: LLMConfigInfo) {
    setCurrent(config);
    setDraft(editConnection(config));
  }

  useEffect(() => {
    active.current = true;
    const controller = new AbortController();
    void awaitSetup(fetchLLMConfig(base, controller.signal)).then(config => {
      if (!controller.signal.aborted) showConfig(config);
    }).catch(() => {
      if (!controller.signal.aborted) {
        controller.abort();
        setProblem("读不到聊天设置。请等桌宠连接后，点击右上角的刷新按钮。");
      }
    });
    return () => {
      active.current = false;
      controller.abort();
      lookup.current?.abort();
    };
  }, [base]);

  function resetCatalog() {
    lookup.current?.abort();
    lookup.current = null;
    setReading(false);
    setCatalog([]);
    setHint("");
  }

  function update(changes: Partial<ModelDraft>) {
    setDraft(previous => previous && { ...previous, ...changes });
    setProblem("");
    setNotice("");
  }

  function select(kind: string, url?: string) {
    if (!draft || !current) return;
    resetCatalog();
    update(changeDestination(draft, current, kind, url));
  }

  async function readModels() {
    if (!draft) return;
    resetCatalog();
    const error = localAddressError(draft.base_url);
    if (error) { setHint(error); return; }
    const controller = new AbortController();
    lookup.current = controller;
    setReading(true);
    setProblem("");
    setNotice("");
    try {
      const names = await awaitSetup(fetchLocalModels(base, draft.base_url.trim(), draft.api_key, controller.signal));
      if (controller.signal.aborted) return;
      setCatalog(names);
      if (names.length === 1) update({model: names[0]});
      setHint(names.length === 0 ? "服务未列出可用模型。先加载模型，或手动填写名称。" :
        names.length === 1 ? "已填入本机模型。" : "请选择一个已加载的模型。");
    } catch (error) {
      if (!controller.signal.aborted) {
        setHint("读取失败。请确认本机服务已启动，核对端口和密钥，或手动填写模型名。");
        if (error instanceof SetupTimeout) controller.abort();
      }
    } finally {
      if (lookup.current === controller) {
        lookup.current = null;
        setReading(false);
      }
    }
  }

  async function save() {
    if (!draft || !current || applying || reading) return;
    setNotice("");
    const error = validateModelSettings(draft, current, portable);
    if (error) { setProblem(error); return; }
    setProblem("");
    setApplying(true);
    try {
      const updated = await awaitSetup(updateLLMConfig(base, modelPayload(draft)));
      if (!active.current) return;
      resetCatalog();
      showConfig(updated);
      setNotice("设置已应用。发一句话试试能否正常聊天。");
      onApplied();
    } catch (error) {
      setProblem(error instanceof SetupTimeout
        ? "还没收到结果。请稍后点击右上角的刷新按钮，确认当前设置。"
        : "未能应用设置。请检查服务地址、模型名和密钥，再试一次。");
    } finally {
      setApplying(false);
    }
  }

  const heading = (
    <div className="connection-heading">
      <div className="card-label">{t("聊天模型")}</div>
      {onOpenSetup && <button type="button" className="ghost-btn" data-open-setup disabled={applying || enrolling}
        onClick={() => { resetCatalog(); update({api_key: "", cliproxy_acknowledged: false}); onOpenSetup(); }}>
        {t("重新打开设置向导")}
      </button>}
    </div>
  );
  if (!draft || !current) return (
    <div className="panel-card connection-card">
      {heading}
      {problem ? <p role="alert">{t(problem)}</p> : <p role="status">{t("正在读取聊天设置…")}</p>}
    </div>
  );

  const local = draft.local_model;
  const kind = connectionKind(draft.base_url, local);
  const proxy = kind === "cliproxy";
  const direct = kind === "gemini" || kind === "grok";
  const hasKey = matchesKey(draft, current);
  const configured = current.local_model || current.api_key_masked || connectionKind(current.base_url, false) === "cliproxy"
    || (!portable && connectionKind(current.base_url, false) === "custom");
  return (
    <div className="panel-card connection-card">
      {heading}
      {configured && <p className="connection-current">{t("当前设置")} <strong>{current.model}</strong></p>}
      {portable && !configured && direct && (
        <div className="local-welcome">
          <strong>{t("先试试问她「现在几点了？」")}</strong>
          <p>{t("想继续聊天，填入自己的 API 密钥，或选择已在电脑上启动的本机模型。想听她说话，可以去「声线」里试听。")}</p>
        </div>
      )}
      <label className="field-row">
        {t("连接方式")}
        <select data-connection-kind className="select-input" disabled={applying} value={kind}
          onChange={e => select(e.target.value)}>
          <option value="gemini">{t("Gemini 直连")}</option>
          <option value="grok">{t("Grok 直连 · 文本测试")}</option>
          <option value="custom">{t("其他 OpenAI 兼容接口")}</option>
          <option value="local">{t("本机部署 · OpenAI 兼容")}</option>
          <option value="cliproxy">{t("CLIProxy · 高风险")}</option>
        </select>
      </label>

      {proxy && (
        <section className="connection-warning" aria-label={t("CLIProxy 风险与免责声明")}>
          <strong><ShieldAlert size={17} />{t("高风险 · CLIProxy 免责声明")}</strong>
          <p>{t("即使地址在本机，第三方代理仍可能记录或转发聊天、记忆片段、语音和画面。使用方式可能违反上游条款，导致账号受限、停用或产生额外费用。")}</p>
          <p>{t("极其猫不提供代理、账号或授权，不保证代理安全或可用。请自行核实授权并承担风险。有疑问请选官方 API 或本机模型。")}</p>
          <label className="connection-check"><input data-proxy-consent type="checkbox" disabled={applying}
            checked={draft.cliproxy_acknowledged} onChange={e => update({cliproxy_acknowledged: e.target.checked})} />
            {t("我已阅读免责声明，已获授权并愿意承担风险。")}</label>
        </section>
      )}

      {local && (
        <div className="local-welcome">
          <strong>{t("先在电脑上启动服务并加载模型")}</strong>
          <p>{t("选择你使用的软件，下面会填入常用地址。普通聊天能用文本模型，陪看需要视觉模型。麦克风输入会先转成文字。")}</p>
          <div className="connection-presets">
            {localPresets.map(({ name, url }) => (
              <button key={name} type="button" className="ghost-btn" disabled={applying}
                title={url} aria-pressed={draft.base_url === url} onClick={() => select("local", url)}>
                {name}
              </button>
            ))}
          </div>
        </div>
      )}

      {direct || proxy ? (
        <div className="connection-host">
          {proxy ? t("请先启动本机代理，后台模型任务保持关闭。") : t("服务地址")}
          <code>{draft.base_url}</code>
        </div>
      ) : (
        <label className="field-row">
          {local ? t("本机地址") : t("服务地址（Base URL）")}
          <input value={draft.base_url} disabled={applying} spellCheck={false} autoComplete="off"
            onChange={e => select(connectionKind(e.target.value, local), e.target.value)}
            placeholder={local ? localPresets[0].url : "https://example.com/v1"} />
        </label>
      )}

      <label className="field-row">
        <span>{local ? t("本机密钥") : proxy ? t("代理访问密钥") : t("API 密钥")}{hasKey ? t("（已配置）") : local || proxy ? t("（选填）") : ""}</span>
        <input type="password" autoComplete="new-password" spellCheck={false} value={draft.api_key} disabled={applying}
          onChange={e => { resetCatalog(); update({api_key: e.target.value}); }}
          placeholder={hasKey ? t("留空沿用当前密钥") : proxy ? t("代理访问密钥") : local ? t("未设置密钥时留空") : t("粘贴服务商提供的 API Key")} />
        {proxy && <small>{t("仅填代理密钥，勿填账号密码或令牌")}</small>}
        {portable && <small>{t("密钥仅在本次运行期间使用，退出后不保存。")}</small>}
        {!portable && window.petApi?.previewMode && <small>{t("开发预览仅本次生效。")}</small>}
      </label>

      {local && (
        <div className="field-row">
          <button type="button" className="ghost-btn" disabled={applying || reading} onClick={() => void readModels()}>
            {reading ? t("正在读取本机模型…") : t("获取模型列表")}
          </button>
          {catalog.length > 1 && (
            <select className="select-input" aria-label={t("可用本机模型")} disabled={applying}
              value={catalog.includes(draft.model) ? draft.model : ""} onChange={e => update({model: e.target.value})}>
              <option value="" disabled>{t("请选择模型（{0} 个）", catalog.length)}</option>
              {catalog.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
          )}
          {hint && <span role="status">{t(hint)}</span>}
        </div>
      )}

      <label className="field-row">
        {t("模型名称")}
        <input value={draft.model} disabled={applying || reading} spellCheck={false}
          onChange={e => update({model: e.target.value})}
          placeholder={local ? t("手填模型名，或从上方列表选择") : t("服务提供的模型名称")} />
      </label>

      <details className="connection-advanced">
        <summary>{proxy ? t("更多选项 · 回复随机性") : draft.use_for_background
          ? t("更多选项 · 回复随机性 · 后台任务已勾选") : t("更多选项 · 回复随机性与后台任务")}</summary>
        <label className="slider-row">
          <span>{t("回复随机性 ({0})", draft.temperature.toFixed(2))}</span>
          <input type="range" min={0} max={1.5} step={0.05} value={draft.temperature} disabled={applying}
            onChange={e => update({temperature: Number(e.target.value)})} />
        </label>
        {!proxy && <label className="connection-check">
          <input type="checkbox" checked={draft.use_for_background} disabled={applying}
            onChange={e => update({use_for_background: e.target.checked})} />
          {local ? t("也用这个本机模型陪看视频、整理记忆。请确认服务是否在本机运行。")
            : t("允许此接口陪看视频、整理记忆。授权的画面、录音和相关记忆可能发给服务商并产生费用。")}
        </label>}
      </details>

      {problem && <p role="alert">{t(problem)}</p>}
      {notice && <p className="connection-saved" role="status">{t(notice)}</p>}
      <button type="button" data-apply-connection className="primary-btn" disabled={applying || reading || (proxy && !draft.cliproxy_acknowledged)}
        onClick={() => void save()}>
        <Save size={15} />
        {applying ? t("正在应用…") : local ? t("应用本机模型") : proxy ? t("确认使用 CLIProxy") : t("应用 API 设置")}
      </button>
    </div>
  );
}
