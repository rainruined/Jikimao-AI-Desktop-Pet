import { AudioLines, ChevronRight, KeyRound, Languages, Mic, MicOff, Monitor, Moon, ShieldCheck, Sun, Tv, UserRound } from "lucide-react";
import { t } from "../i18n";
import type { PetSettings } from "../types/pet";
import { herSections, sharedSections, type SettingsSection } from "../services/consoleView";
import { BackgroundSettings } from "./BackgroundSettings";
import { ConnectionSettings } from "./ConnectionSettings";
import { ConversationSettings } from "./ConversationSettings";
import { OwnerSettings } from "./OwnerSettings";
import { ToolSettings } from "./ToolSettings";
import { VoiceEnrollment } from "./VoiceEnrollment";
import "./SettingsPage.css";

const sections = {
  model: { icon: KeyRound, label: "聊天模型", about: "每个角色单独保存连接和密钥。" },
  language: { icon: Languages, label: "回复语言", about: "回复使用的语言和字幕翻译。" },
  companion: { icon: Tv, label: "陪看与用量", about: "陪看时的发言频率和每日用量上限。" },
  tools: { icon: ShieldCheck, label: "工具权限", about: "角色可以使用的功能，按需开启。" },
  owner: { icon: UserRound, label: "我的称呼", about: "所有角色共用的名字和称呼。" },
  audio: { icon: Mic, label: "麦克风与界面", about: "这台电脑上的所有角色共用麦克风、声纹和音量设置。" },
} as const;

type Props = {
  section: SettingsSection;
  onSection: (section: SettingsSection) => void;
  base: string;
  preview: boolean;
  settingsKey: string;
  refresh: number;
  roleId?: string;
  roleName: string;
  connected: boolean;
  watching: boolean;
  onToggleWatch: () => void;
  micOn: boolean;
  micStatus: string;
  onToggleMic: () => void;
  settings: PetSettings;
  onUpdateSettings: (next: PetSettings) => void;
  enrolling: boolean;
  onEnrolling: (active: boolean) => void;
  registered?: boolean;
  onRegistered: (registered?: boolean) => void;
  onVoiceSetup?: () => void;
  onOpenSetup?: () => void;
  onOpenVoice: () => void;
  onApplied: () => void;
  onRoleChanged: () => void;
};

export function SettingsPage(props: Props) {
  const { section, onSection, base, settingsKey, roleId, roleName, onRoleChanged } = props;
  const item = sections[section];
  // Two groups answer the only question that matters here: whose setting is this?
  const group = (ids: readonly SettingsSection[], title: string, hers: boolean) =>
    <div role="group" aria-label={title} data-scope={hers ? "her" : "shared"}>
      <b>{title}</b>
      {ids.map(id => {
        const { icon: Icon, label } = sections[id];
        return <button type="button" key={id} data-settings-section={id} aria-pressed={section === id} onClick={() => onSection(id)}>
          <Icon size={17}/><span>{t(label)}</span>
        </button>;
      })}
    </div>;
  return <div className="settings-workspace">
    <nav className="settings-sections" aria-label={t("设置 & API")}>
      {group(herSections, roleName ? t("角色设置 · {0}", roleName) : t("角色设置"), true)}
      {group(sharedSections, t("通用设置"), false)}
    </nav>
    <div className="settings-content" data-section={section} key={section}>
      <header><h2>{t(item.label)}</h2><p>{t(item.about)}</p></header>
      {section === "model" && <ConnectionSettings key={"connection-" + settingsKey} base={base} expectedRoleId={roleId}
        onOpenSetup={props.onOpenSetup} watching={props.watching} enrolling={props.enrolling}
        onApplied={props.onApplied} onRoleChanged={onRoleChanged}/>}
      {section === "language" && <>
        <ConversationSettings key={"reply-" + settingsKey} base={base} expectedRoleId={roleId} onRoleChanged={onRoleChanged}/>
        <button type="button" className="panel-card desk-link" onClick={props.onOpenVoice}>
          <AudioLines size={18}/><span><b>{t("声线")}</b><small>{t("更换主语言后，请选择支持该语言的音色。")}</small></span><ChevronRight size={17}/>
        </button>
      </>}
      {section === "companion" && <>
        <div className="panel-card desk-watch-row">
          <span><b>{t("一起看")}</b><small>{t("一起看会分享电脑画面，可能产生模型费用。")}</small></span>
          <button type="button" className={props.watching ? "ghost-btn" : "primary-btn"} aria-pressed={props.watching}
            disabled={!props.watching && !props.connected} onClick={props.onToggleWatch}>
            <Tv size={16}/>{t(props.watching ? "结束一起看" : "开始一起看")}</button>
        </div>
        <BackgroundSettings key={"background-" + settingsKey} expectedRoleId={roleId} base={base} refresh={props.refresh}
          onRoleChanged={onRoleChanged}/>
      </>}
      {section === "tools" && <ToolSettings key={"tools-" + settingsKey} base={base} expectedRoleId={roleId} onRoleChanged={onRoleChanged}/>}
      {section === "owner" && <OwnerSettings key={"owner-" + base} base={base}/>}
      {section === "audio" && <DeviceSettings {...props}/>}
    </div>
  </div>;
}

const brightness = [
  { id: "system", icon: Monitor, label: "跟随系统" },
  { id: "light", icon: Sun, label: "浅色" },
  { id: "dark", icon: Moon, label: "深色" },
] as const;

function DeviceSettings({ base, preview, connected, micOn, micStatus, onToggleMic, settings, onUpdateSettings, enrolling, onEnrolling,
  registered, onRegistered, onVoiceSetup }: Props) {
  const change = (part: Partial<PetSettings>) => onUpdateSettings({ ...settings, ...part });
  return <>
    <section className="panel-card audio-control">
      <div className="audio-heading">
        <div>
          <h3 className="card-label">{t("麦克风")}</h3>
          {micStatus && <p className="skin-desc mic-status" data-mic-status role="status">{micStatus}</p>}
        </div>
        <button type="button" className="ghost-btn" data-settings-mic aria-pressed={micOn}
          onClick={onToggleMic} disabled={enrolling || (!micOn && !connected)}>
          {micOn ? <Mic size={17}/> : <MicOff size={17}/>}{t(micOn ? "关闭麦克风" : "打开麦克风")}
        </button>
      </div>
      {preview && <>
        <label className="toggle-row">
          <span>{t("启动桌宠时自动开启麦克风")}</span>
          <input type="checkbox" checked={settings.autoStartMic} onChange={e => change({ autoStartMic: e.target.checked })}/>
        </label>
        <label className="toggle-row">
          <span>{t("麦克风只回应本人")}
            <small data-voice-optional>{t("声纹登记可选，未登记也能开麦。")}{registered === false && <> {t("登记后才能识别你的声音。")}</>}</small></span>
          <input data-only-owner type="checkbox" disabled={!registered || !connected}
            checked={Boolean(registered && connected && settings.ownerOnly)} onChange={e => change({ ownerOnly: e.target.checked })}/>
        </label>
      </>}
      <label className="slider-row">
        <span>{t("语音音量 ({0}%)", Math.round(settings.volume * 100))}</span>
        <input type="range" min={0} max={1} step={.05} value={settings.volume} onChange={e => change({ volume: Number(e.target.value) })}/>
      </label>
      <details className="audio-advanced">
        <summary>{t("高级收音设置")}</summary>
        {preview && <>
          <label className="field-row">
            <span>{t("声纹门槛（只回应本人或一起看时）")}</span>
            <select className="select-input" value={settings.voiceMargin} disabled={!registered || !connected}
              onChange={e => change({ voiceMargin: Number(e.target.value) })}>
              <option value={0}>{t("使用登记阈值")}</option>
              <option value={0.05}>{t("稍严 · 提高 0.05")}</option>
              <option value={0.1}>{t("严格 · 提高 0.10")}</option>
            </select>
          </label>
          <p className="skin-desc">{t("登记后生效。一起看时会比对桌面外放。门槛过高可能漏掉短句。")}</p>
        </>}
        <label className="slider-row">
          <span>{t("人声触发阈值（VAD） {0}%", settings.positiveSpeechThreshold)}</span>
          <input type="range" min={20} max={90} step={5} value={settings.positiveSpeechThreshold}
            onChange={e => change({ positiveSpeechThreshold: Number(e.target.value) })}/>
        </label>
        {!window.petApi?.localPort && <label className="field-row">
          <span>{t("后端 WebSocket 地址")}</span>
          <input value={settings.backendWsUrl} onChange={e => change({
            backendWsUrl: e.target.value,
            backendHttpUrl: e.target.value.replace(/^ws:/i, "http:").replace(/^wss:/i, "https:").replace(/\/client-ws\/?$/i, ""),
          })}/>
        </label>}
      </details>
    </section>
    <VoiceEnrollment key={"voiceprint-" + base + (onVoiceSetup ? "-standby" : "")} base={base} disabled={!connected} micOn={micOn}
      onActive={onEnrolling} onRegistration={onRegistered} onVoiceSetup={onVoiceSetup}/>
    <section className="panel-card">
      <h3 className="card-label">{t("界面")}</h3>
      <div className="toggle-row brightness-row">
        <span>{t("明暗")}</span>
        <div className="segments" role="group" aria-label={t("明暗")}>
          {brightness.map(({ id, icon: Icon, label }) => <button key={id} type="button" data-color-mode={id}
            aria-pressed={settings.colorMode === id} onClick={() => change({ colorMode: id })}><Icon size={14}/>{t(label)}</button>)}
        </div>
      </div>
      <label className="toggle-row">
        <span>{t("显示右上角工具栏。隐藏后，右键点击角色也能操作。")}</span>
        <input type="checkbox" checked={settings.showFloatingPill} onChange={e => {
          change({ showFloatingPill: e.target.checked });
          if (!e.target.checked) window.petApi?.updateComponentHover("floating-pill", false);
        }}/>
      </label>
    </section>
  </>;
}
