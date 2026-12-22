import React, { useEffect, useRef, useState } from "react";
import { language, roleDisplayName, t } from "../i18n";
import { LanguagePicker } from "../LanguagePicker";
import { CloudModelPresets } from "./CloudModelPresets";
import { ProviderGuide } from "./ProviderGuide";
import {
  ArrowLeft, ArrowRight, AudioLines, Check, ChevronRight, Cloud, KeyRound, MessagesSquare, Monitor,
  Cat, MoonStar, PawPrint, Plus, ShieldAlert, Sparkles, UserRound, X,
} from "lucide-react";
import { fetchLLMConfig, fetchLocalModels, RoleChanged, updateLLMConfig } from "../services/api";
import type { LLMConfigInfo } from "../types/pet";
import { invalidConnectionHint, localAddressError, localPresets } from "../services/modelConnection";
import { studioRequest, type Catalog } from "../services/studio";
import {
  awaitSetup, hasSetupConnection, mainRole, sameSetupProfile, setupConnection, setupPayload, setupProvider,
  setupRole, SetupTimeout, validateConnection, type ConnectionDraft, type Service, type SetupChoice, type SetupIntent,
} from "../services/welcomeSetup";
import { paletteFor } from "../services/companion";
import { StarDial } from "./StarDial";
import { SetupNewRole } from "./SetupNewRole";
import "./WelcomeSetup.css";

const steps = ["choose", "connect", "role"] as const;
type Step = "welcome" | "voice" | "create" | typeof steps[number];
type Props = {
  base: string;
  expectedRoleId?: string;
  // Who the guide is about while the next character is still connecting.
  shownRoleId?: string;
  onSwitchRole?: (id: string) => void;
  portraitModel?: string;
  getPortrait?: () => string | undefined;
  onFinish: (connected: boolean, roleChanged: boolean, intent?: SetupIntent) => void;
  voice?: React.ReactNode;
  voiceOnly?: boolean;
  closeRequest?: number;
};
const choices = [
  { id: "api", icon: Cloud, name: "云端 API", label: "推荐", detail: "使用 Gemini、Grok 等服务商的 API 密钥。" },
  { id: "local", icon: Monitor, name: "本地模型", label: "", detail: "连接本机运行的 Ollama、LM Studio 或 llama.cpp。" },
  { id: "cliproxy", icon: ShieldAlert, name: "CLIProxy", label: "高风险", detail: "仅适合已自行部署代理、了解账号与隐私风险的用户。" },
] as const;

const titles: Record<SetupChoice, string> = {
  api: "接入云端 API", local: "连接本地模型", cliproxy: "使用 CLIProxy",
};
const labels = { choose: "选择方式", connect: "配置模型", role: "设置角色" };

export function WelcomeSetup(props: Props) {
  if (props.voiceOnly && !props.voice) return null;
  return <SetupDialog key={props.voiceOnly ? "voice" : "welcome-" + props.base + "-" + props.expectedRoleId} {...props} />;
}

function SetupDialog({ base, expectedRoleId, shownRoleId, onFinish, voice, voiceOnly, closeRequest = 0, portraitModel, getPortrait, onSwitchRole }: Props) {
  const [step, setStep] = useState<Step>(voiceOnly ? "voice" : "welcome");
  const [draft, setDraft] = useState(() => setupConnection("gemini"));
  const [current, setCurrent] = useState<LLMConfigInfo>();
  const [reload, setReload] = useState(0);
  const [loadFailed, setLoadFailed] = useState(false);
  const [applied, setApplied] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [catalog, setCatalog] = useState<Catalog>();
  const [profileStale, setProfileStale] = useState(false);
  const [address, setAddress] = useState("");
  const [persona, setPersona] = useState("");
  const [applying, setApplying] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState("");
  const [hint, setHint] = useState("");
  const [photo, setPhoto] = useState<{ key: string; src: string }>();
  const takePortrait = useRef(getPortrait);
  takePortrait.current = getPortrait;
  const ready = !!getPortrait;
  const displayId = expectedRoleId || shownRoleId;
  const portraitKey = JSON.stringify([displayId, portraitModel]);
  const portrait = ready && photo?.key === portraitKey ? photo.src : undefined;
  const grok = displayId === "grokchan";
  const starters = ["jikimao_001", "grokchan"];
  const firstRun = onSwitchRole && expectedRoleId && current?.role_id === expectedRoleId &&
    current.active_role_id === expectedRoleId;
  const showPicker = firstRun && starters.includes(expectedRoleId);
  const available = starters.filter(id => current?.connection_roles?.some(role => role.id === id));
  const catName = current?.connection_roles?.find(role => role.id === "jikimao_001")?.name;
  const roleName = current?.role_name && roleDisplayName(current.role_id, current.role_name);
  const newcomer = firstRun && !showPicker && roleName;
  const changing = applying || expectedRoleId === "";
  useEffect(() => {
    if (!ready || portrait) return;
    // The rig can be attached one frame before its first drawable pose.
    // Until it is ready the only placeholder is a symbol, never another outfit.
    let attempts = 0;
    const capture = () => {
      const image = takePortrait.current?.();
      if (image) setPhoto({ key: portraitKey, src: image });
      else if (++attempts < 8) frame = window.requestAnimationFrame(capture);
    };
    let frame = window.requestAnimationFrame(capture);
    return () => window.cancelAnimationFrame(frame);
  }, [ready, portrait, portraitKey]);
  const lookup = useRef<AbortController | null>(null);
  const active = useRef(false);
  const shell = useRef<HTMLDialogElement>(null);
  const hero = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const problem = useRef<HTMLParagraphElement>(null);
  const choice = draft.service === "cliproxy" || draft.service === "local" ? draft.service : "api";
  const owner = catalog && mainRole(catalog);
  const canSkip = step !== "voice" && !applying;
  const configured = applied || hasSetupConnection(current);
  const showProgress = step === "choose" || step === "connect" || step === "role";

  function cancelScan() {
    lookup.current?.abort();
    lookup.current = null;
  }

  React.useLayoutEffect(() => {
    if (!voice && step === "voice") setStep("welcome");
  }, [voice, step]);
  useEffect(() => {
    active.current = true;
    const dialog = shell.current!;
    dialog.showModal();
    return () => { active.current = false; cancelScan(); dialog.close(); };
  }, []);
  useEffect(() => {
    if (voiceOnly || expectedRoleId === "") return;
    const controller = new AbortController();
    setLoadFailed(false);
    void awaitSetup(fetchLLMConfig(base, controller.signal, undefined, expectedRoleId)).then(config => {
      if (expectedRoleId && config.role_id !== expectedRoleId) throw new RoleChanged();
      if (!controller.signal.aborted) setCurrent(config);
    }).catch(cause => {
      if (!controller.signal.aborted) {
        controller.abort();
        setLoadFailed(true);
        if (cause instanceof RoleChanged) setError("角色已切换，请重新设置连接。");
      }
    });
    return () => controller.abort();
  }, [base, voiceOnly, expectedRoleId, reload]);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    heading.current?.closest("main")?.scrollTo(0, 0);
  }, [step]);
  useEffect(() => {
    if (error) problem.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  // The taskbar can ask this window to close too. The same rule as for Escape applies.
  const asked = useRef(closeRequest);
  useEffect(() => {
    if (asked.current === closeRequest) return;
    asked.current = closeRequest;
    dismiss();
  }, [closeRequest]);

  function dismiss() {
    if (!canSkip) return;
    if (step === "create") back("welcome");
    else finish("dismiss");
  }

  function finish(intent: SetupIntent, changed = false) {
    cancelScan();
    onFinish(configured, changed, intent);
  }
  async function pickStarter(id: string) {
    if (!showPicker || !onSwitchRole || changing || id === expectedRoleId || !available.includes(id)) return;
    setApplying(true);
    setError("");
    try {
      const result = await awaitSetup(studioRequest<{active: string}>(base, "/switch",
        { role_id: id, active_role_id: expectedRoleId }), 30000);
      if (result.active !== id) throw new Error();
      if (active.current) onSwitchRole(id);
    } catch {
      if (!active.current) return;
      setApplying(false);
      setError("角色切换失败，请刷新后重试。");
    }
  }
  function update(changes: Partial<ConnectionDraft>) {
    setDraft(prev => ({ ...prev, ...changes }));
    setError("");
  }
  function select(service: Service, url?: string) {
    if (!current || current.invalid_connection) return;
    cancelScan();
    setScanning(false);
    setModels([]);
    setHint("");
    setError("");
    setDraft(setupConnection(service, url, current));
    setStep("connect");
  }
  function back(destination: "choose" | "welcome") {
    cancelScan();
    setScanning(false);
    setDraft(setupConnection("gemini"));
    setError("");
    setStep(destination);
  }
  function roleChanged() {
    back("choose");
    setApplying(false);
    setApplied(false);
    setCurrent(undefined);
    setCatalog(undefined);
    setProfileStale(false);
    setAddress("");
    setPersona("");
    setModels([]);
    setError("角色已切换，请重新设置连接。");
    setReload(n => n + 1);
  }
  async function scan() {
    const invalid = localAddressError(draft.base_url);
    if (invalid) { setError(invalid); return; }
    const controller = new AbortController();
    cancelScan();
    lookup.current = controller;
    setModels([]);
    setError("");
    setHint("");
    setScanning(true);
    try {
      const rows = await awaitSetup(fetchLocalModels(base, draft.base_url.trim(), draft.api_key, controller.signal, draft.role_id, draft));
      if (controller.signal.aborted) return;
      setModels(rows);
      if (rows.length === 1) update({ model: rows[0] });
      setHint(rows.length === 0 ? "还没有可用模型。先加载模型，或手动填写名称。" :
        rows.length === 1 ? "已填入本机模型。" : "从下方列表选一个模型。");
    } catch (cause) {
      if (!controller.signal.aborted) {
        if (cause instanceof RoleChanged) { roleChanged(); return; }
        setError("读取失败。请确认本机服务已启动，检查端口与密钥，或手动填写模型名。");
        if (cause instanceof SetupTimeout) controller.abort();
      }
    } finally {
      if (lookup.current === controller) {
        lookup.current = null;
        setScanning(false);
      }
    }
  }

  async function readRole() {
    setApplying(true);
    setError("");
    setStep("role");
    try {
      const data = await awaitSetup(studioRequest<Catalog>(base));
      if (!active.current) return;
      const uid = current?.role_id || expectedRoleId;
      if (uid && data.active !== uid) { roleChanged(); return; }
      const profile = mainRole(data);
      setCatalog(data);
      setProfileStale(false);
      setAddress(profile?.address_as ?? "");
      setPersona(profile?.persona ?? "");
    } catch {
      setError("暂时读不到角色设定。可以稍后从「角色工坊」修改。");
    } finally { setApplying(false); }
  }

  async function connect() {
    const invalid = validateConnection(draft);
    if (invalid) { setError(invalid); return; }
    setApplying(true);
    setError("");
    try {
      const updated = await awaitSetup(updateLLMConfig(base, setupPayload(draft)));
      if (!active.current) return;
      setCurrent(updated);
    } catch (cause) {
      if (cause instanceof RoleChanged) { roleChanged(); return; }
      setError(cause instanceof SetupTimeout
        ? "暂时还没收到结果。可以先关闭向导，稍后到「设置 & API」确认连接设置。"
        : "应用失败。请核对服务地址、模型名和密钥，再试一次。");
      setApplying(false);
      return;
    }
    setApplied(true);
    setDraft(setupConnection("gemini"));
    await readRole();
  }

  async function save() {
    const intent = configured ? "chat" : "try";
    if (!owner) { finish(intent); return; }
    let profile;
    try {
      profile = setupRole(owner, address, persona);
    } catch {
      setError("请检查称呼和角色设定。称呼限一行，最多 24 个字。");
      return;
    }
    if (!profile) { finish(intent); return; }
    setApplying(true);
    setError("");
    try {
      const latest = await awaitSetup(studioRequest<Catalog>(base));
      if (!active.current) return;
      if (latest.active !== owner.id) { roleChanged(); return; }
      if (!sameSetupProfile(owner, latest)) {
        setApplying(false);
        setProfileStale(true);
        setError("角色设定已有更新。请先复制要保留的内容，再重新读取角色。");
        return;
      }
      await awaitSetup(studioRequest(base, "/save", { profile, activate: true }));
      if (active.current) finish(intent, true);
    } catch (cause) {
      setApplying(false);
      setError(cause instanceof SetupTimeout
        ? "暂时还没收到保存结果。可以先关闭向导，稍后去「角色工坊」确认。"
        : "没有保存角色设定。请检查内容，或先沿用现有设定。");
    }
  }

  return (
    <dialog ref={shell} className="setup-shell" lang={language()} data-step={step} data-voice-only={voiceOnly || undefined}
      aria-labelledby="setup-title"
      onCancel={e => { e.preventDefault(); dismiss(); }}>
      <aside>
        <div className="her-sky" aria-hidden="true"><StarDial role={expectedRoleId || shownRoleId || "jikimao_001"}/></div>
        <div className="setup-brand">
          <svg width="32" height="32" viewBox="0 0 32 32" fill="none" aria-hidden="true">
            <path fill="currentColor" d="M14 3C16 13 17 15 27 17C17 19 16 21 14 31C12 21 11 19 1 17C11 15 12 13 14 3Z"/>
            <path className="brand-spark" d="M26 0Q27 5 32 6Q27 7 26 12Q25 7 20 6Q25 5 26 0Z"/>
          </svg>
          {language() === "zh" ? <>极其猫 <span>Gemini-chan</span></> : language() === "ja" ? "とてもねこ" : "Gemini-chan"}
        </div>
        <div className="setup-hero" ref={hero} aria-hidden="true">
          {step !== "create" && <div className="setup-portrait">
            {portrait
              ? <img key={portraitKey} src={portrait} alt="" draggable={false} data-live-portrait data-portrait-role={displayId} data-portrait-model={portraitModel}/>
              : grok ? <MoonStar className="setup-placeholder" aria-hidden />
                : displayId === "jikimao_001" ? <Cat className="setup-placeholder" aria-hidden />
                : <UserRound className="setup-placeholder" aria-hidden />}
          </div>}
        </div>
        {showProgress && <ol className="setup-progress" aria-label={t("设置进度")}>
          {steps.map((id, index) =>
            <li key={id} aria-current={step === id ? "step" : undefined}>
              <span>0{index + 1}</span>{t(labels[id])}
            </li>)}
        </ol>}
      </aside>
      <section>
        <header>
          {(step === "choose" || step === "connect" || step === "create") && <button type="button" data-setup-back disabled={applying}
            onClick={() => back(step === "connect" ? "choose" : "welcome")}>
            <ArrowLeft size={17} aria-hidden />{t(step === "connect" ? "重新选择" : "返回欢迎页")}</button>}
          <div className="setup-language"><LanguagePicker compact /></div>
          {step !== "voice" && step !== "create" && <button type="button" data-setup-skip disabled={!canSkip} onClick={dismiss}
            aria-label={t(step === "role" ? "沿用现有角色设定" : "稍后设置")}>
            {step !== "welcome" && t(step === "role" ? "沿用现有设定" : "稍后设置")} <X size={17} aria-hidden />
          </button>}
        </header>
        <main data-service={step === "connect" ? choice : undefined}>
          <h1 ref={heading} tabIndex={-1} id="setup-title">
            {t(step === "welcome" ? configured ? "欢迎回来" : "见到你真好"
              : step === "create" ? "导入 Live2D，创建角色"
              : step === "voice" ? voiceOnly ? "本人声纹" : "先让她记住你的声音" : step === "choose" ? "想用哪种方式聊天？"
              : step === "connect" ? titles[choice] : !catalog ? "设置角色"
              : !owner ? "沿用当前角色" : "想让我怎么称呼你？")}
            {step === "welcome" && <Sparkles size={24} aria-hidden />}
            {step === "voice" && <small>{t("可选")}</small>}
          </h1>
          {step === "welcome" && <>
            {showPicker && <div className="setup-roles" role="group" aria-label={t("选择桌面伙伴")}>
              {available.map(id => <button key={id} type="button" data-setup-role={id} data-theme={paletteFor(id)}
                aria-pressed={id === expectedRoleId} disabled={changing} onClick={() => void pickStarter(id)}>
                {id === "grokchan" ? <MoonStar size={17}/> : <Cat size={17}/>}
                {id === "grokchan" ? t("Grok 酱") : catName && language() === "zh" ? roleDisplayName(id, catName) : t("极其猫")}
              </button>)}
              <button type="button" data-setup-create disabled={changing} onClick={() => { setError(""); setStep("create"); }}>
                <Plus size={17} aria-hidden />{t("新建角色")}<span>Live2D</span>
              </button>
            </div>}
            <p className="setup-greeting" data-setup-created={newcomer ? expectedRoleId : undefined}>
              {changing ? t("正在切换角色…") : configured && current
                ? t("已为{0}选好聊天模型「{1}」。", roleName || t("当前角色"), current.model)
                : newcomer ? t("「{0}」已准备好。可以先体验，也可以为这个角色连接聊天模型。", newcomer)
                : grok ? t("嘴硬的吸血鬼大小姐，遇到新鲜事就想打电话告诉爸爸。")
                : t("摸摸头，问问现在几点，或写下今天的日记。")}
            </p>
            <div className="setup-start">
              {configured
                ? <button type="button" data-setup-keep disabled={changing} onClick={() => finish("chat")}>
                    <span className="setup-symbol"><MessagesSquare size={23} aria-hidden /></span>
                    <span><strong>{t("保留当前连接")}</strong>
                      {t("直接打开打字框，沿用这个角色的设置。")}</span>
                    <ArrowRight size={20} aria-hidden />
                  </button>
                : <button type="button" data-setup-quick disabled={changing} onClick={() => finish("try")}>
                    <span className="setup-symbol">{grok ? <MoonStar size={23}/> : <PawPrint size={23} aria-hidden />}</span>
                    <span><strong>{t("先体验桌宠")}</strong>
                      {t("不用密钥，也不用开麦。")}</span>
                    <ArrowRight size={20} aria-hidden />
                  </button>}
              <button type="button" data-setup-connect disabled={changing} onClick={() => setStep("choose")}>
                <span className="setup-symbol"><MessagesSquare size={23} aria-hidden /></span>
                <span><strong>{t(configured ? "更换聊天模型" : "连接聊天模型")}</strong>
                  {t("用自己的 API 密钥或本机模型，打字或语音聊天。")}</span>
                <ChevronRight size={20} aria-hidden />
              </button>
            </div>
            {voice && <button className="setup-voice-link" type="button" data-setup-voice disabled={changing} onClick={() => setStep("voice")}>
              <AudioLines size={20} aria-hidden />
              <span><strong>{t("登记声纹")}<small>{t("可选")}</small></strong>
                {t("帮她认出你的声音。也可以稍后在设置里录。")}</span>
              <ChevronRight size={18} aria-hidden />
            </button>}
          </>}
          {step === "create" && onSwitchRole && expectedRoleId && <SetupNewRole
            base={base} activeId={expectedRoleId} roles={current?.connection_roles ?? []}
            hero={hero.current} saving={applying} onSaving={setApplying} onCreated={onSwitchRole}/>}
          {step === "voice" && <>
            <p>{t(voiceOnly ? "所有角色共用这份本机声纹。" : "不录声纹也能开麦。录好后，她能更好地区分你和视频里或身边的其他声音。")}</p>
            {voice}
          </>}
          {step === "choose" && <>
            {roleName && <strong>{t("{0} 的聊天模型", roleName)}</strong>}
            {!current && (loadFailed
              ? <button className="setup-link" onClick={() => { setError(""); setReload(n => n + 1); }}>{t("重新读取角色")}</button>
              : <p role="status">{t("正在读取聊天设置…")}</p>)}
            {current?.invalid_connection ? <p role="alert">{t(invalidConnectionHint)}</p>
              : <p>{t(configured ? "只会更换当前角色的连接。其他角色不受影响。" : "聊天需要连接模型。还没准备好，可以先体验桌宠。")}</p>}
            <div className="setup-options">
              {choices.map(({ id, name, icon: Icon, label, detail }) =>
                <button key={id} data-setup-kind={id} disabled={!current || current.invalid_connection}
                  onClick={() => current && select(id === "api" ? setupProvider(current) : id)}>
                  <span className="setup-icon"><Icon size={23}/></span>
                  <span><strong>{t(name)}{label && <small>{t(label)}</small>}</strong>{t(detail)}</span>
                  <ChevronRight size={19} />
                </button>)}
            </div>
            <button className="setup-link" data-setup-profile type="button"
              disabled={expectedRoleId === ""} onClick={() => void readRole()}>
              {t(configured ? "保留当前连接，查看角色设定" : "暂不连接，先设置角色")} <ArrowRight size={16} />
            </button>
          </>}
          {step === "connect" && <>
            {roleName && <strong>{t("{0} 的聊天模型", roleName)}</strong>}
            {(configured || current?.remember_key || current?.use_for_background) && <p className="setup-replace" data-setup-replace>
              {t("应用后会替换这个角色的连接，并关闭后台任务。")}
              {current?.remember_key && !draft.remember_key && <> {t("原先保存的密钥也会移除。")}</>}
              {draft.service === "grok" && draft.grok_voice && <> {t("这个角色会继续使用 Grok Voice 识别语音，单独计费。")}</>}
            </p>}
            {choice === "api" && <p>{t("聊天和相关记忆片段会发给所选服务商，开启语音或看屏后还可能发送录音或画面。API 可能按用量计费。")}</p>}
            {choice === "local" && <p>{t("先在电脑上启动推理服务并加载模型。极其猫会连接它，不会替你下载模型。")}</p>}
            {choice === "cliproxy" && <div className="setup-warning">
              <strong><ShieldAlert size={19} />{t("风险提示与免责声明")}</strong>
              <p>{t("CLIProxy 是第三方代理。即使地址在本机，对话、记忆片段、语音和画面仍可能被记录或转发。使用方式可能违反上游条款，导致账号受限、停用或产生额外费用。")}</p>
              <p>{t("极其猫不提供代理、账号或授权，不保证第三方服务的安全性与可用性。请自行核实授权并承担使用风险。有疑问请返回选择官方 API 或本地模型。")}</p>
            </div>}
            <fieldset disabled={applying || scanning}>
              {choice === "api" && <label>{t("服务商")}
                <select value={draft.service} onChange={e => select(e.target.value as Service)}>
                  <option value="gemini">Google Gemini</option>
                  <option value="grok">xAI Grok</option>
                  <option value="deepseek">DeepSeek</option>
                  <option value="custom">{t("其他兼容 OpenAI 的云服务")}</option>
                </select>
              </label>}
              {choice === "local" && <div className="setup-presets">
                {localPresets.map(preset => <button key={preset.url} aria-pressed={draft.base_url === preset.url}
                  onClick={() => select("local", preset.url)}>{preset.name}</button>)}
              </div>}
              {choice === "cliproxy" && <label className="setup-ack">
                <input type="checkbox" checked={draft.acknowledged}
                  onChange={e => update({ acknowledged: e.target.checked })} />
                {t("我已阅读免责声明，已获授权并愿意承担风险。")}
              </label>}
              {(draft.service === "custom" || choice === "local") && <label>{t("服务地址")}
                <input data-setup-endpoint autoComplete="off" spellCheck={false} value={draft.base_url}
                  placeholder={choice === "local" ? localPresets[0].url : "https://example.org/v1"}
                  onChange={e => select(draft.service, e.target.value)} />
              </label>}
              {choice !== "local" && draft.service !== "custom" && <p className="setup-endpoint">
                {t(choice === "cliproxy" ? "请先自行启动代理" : "接口地址")}　{draft.base_url}
              </p>}
              {choice === "api" && <ProviderGuide key={draft.service} kind={draft.service}/>}
              <label>{t(choice === "api" ? "API 密钥" : choice === "local" ? "本机密钥（选填）" : "代理密钥（选填）")}
                <input data-setup-key type="password" value={draft.api_key} autoComplete="new-password" spellCheck={false}
                  placeholder={t(choice === "api" ? "粘贴你的 API Key" : choice === "local" ? "服务未设置密钥时留空" : "只填代理访问密钥，请勿输入账号密码")}
                  onChange={e => { setHint(""); setModels([]); update({ api_key: e.target.value,
                    remember_key: e.target.value.trim() ? draft.remember_key : false }); }} />
              </label>
              {current?.role_id && current.can_remember_key && choice !== "cliproxy" &&
                (choice === "api" || draft.api_key.trim()) && (
                  <label className="setup-remember">
                    <input data-remember-key type="checkbox" checked={Boolean(draft.remember_key)}
                      onChange={e => update({ remember_key: e.target.checked })} />
                    {t("仅为这个角色记住密钥，用当前 Windows 账户加密保存")}
                  </label>
                )}
              <label>{t("模型名称")}
                <span className="setup-model">
                  <input data-setup-model autoComplete="off" value={draft.model} spellCheck={false}
                    placeholder={t(choice === "local" ? "输入或读取已加载的模型" : "服务商提供的模型名称")}
                    onChange={e => update({ model: e.target.value })} />
                  {choice === "local" && <button type="button" data-setup-scan onClick={() => void scan()}>
                    {t(scanning ? "读取中…" : "读取模型")}
                  </button>}
                </span>
              </label>
              {(draft.service === "gemini" || draft.service === "deepseek") && <CloudModelPresets wizard
                deepseek={draft.service === "deepseek"} value={draft.model} onPick={model => update({model})} />}
              {models.length > 1 && <select aria-label={t("已加载的本地模型")} value={models.includes(draft.model) ? draft.model : ""}
                onChange={e => update({ model: e.target.value })}>
                <option value="" disabled>{t("选择本地模型")}</option>
                {models.map(name => <option key={name} value={name}>{name}</option>)}
              </select>}
              {hint && <p role="status">{t(hint)}</p>}
            </fieldset>
            <p className="setup-footnote"><KeyRound size={16}/><span>
              {choice !== "cliproxy" && (choice === "api" || draft.api_key.trim()) && !draft.remember_key
                ? t("密钥仅在本次运行时使用，下次需重新填写。")
                : current?.role_id ? t("每个角色单独保存连接方式和模型。") : t("连接设置仅本次有效。退出后需重新连接。")}{" "}
              {choice === "cliproxy" ? t("代理仅用于前台对话。重启后需重新确认。") : t("后台任务默认关闭。")}
            </span></p>
          </>}
          {step === "role" && <>
            <p>{t(applied ? "已应用连接设置，发送第一条消息时才会尝试对话。"
              : configured ? "已保留这个角色原来的连接。" : "可以先问「现在几点了？」。想聊天时再去「设置 & API」连接模型。")}</p>
            {owner && <fieldset disabled={applying}>
              <label>{t("称呼（选填）")}
                <input data-setup-address value={address} autoComplete="off" maxLength={24} placeholder={catalog?.default_address || "ご主人様"}
                  onChange={e => setAddress(e.target.value)} />
              </label>
              <label>{t("角色设定（选填）")}
                <textarea data-setup-persona value={persona} rows={4} maxLength={6000}
                  placeholder={t("比如，喜欢科幻电影，说话简短，聊剧情前会先问我看到了哪儿。")}
                  onChange={e => setPersona(e.target.value)} />
              </label>
              <p>{t("留空时沿用默认设定和称呼「{0}」。稍后也能在「角色工坊」里修改。", catalog?.default_address || "ご主人様")}</p>
            </fieldset>}
            {catalog && !owner && <p>{t("保留你现在的角色。如需修改，请打开「角色工坊」。")}</p>}
            {(!catalog || profileStale) && !applying &&
              <button className="setup-link" data-setup-reload-profile onClick={() => void readRole()}>{t("重新读取角色")}</button>}
          </>}
          {error && <p role="alert" ref={problem}>{t(error)}</p>}
          {(step === "connect" || step === "role") && <button type="button" className="setup-continue" data-setup-next
            disabled={applying || scanning || profileStale || (step === "connect" && choice === "cliproxy" && !draft.acknowledged)}
            onClick={() => void (step === "connect" ? connect() : save())}>
            {t(applying ? "正在应用…" : step === "connect" ? "应用并继续" : configured ? "开始聊天" : "进入桌面")}
            {step === "role" ? <Check size={18}/> : <ArrowRight size={18}/>}
          </button>}
        </main>
      </section>
    </dialog>
  );
}
