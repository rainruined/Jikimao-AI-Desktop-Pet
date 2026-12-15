import React, { useEffect, useRef, useState } from "react";
import { language, t } from "../i18n";
import { LanguagePicker } from "../LanguagePicker";
import {
  ArrowLeft, ArrowRight, Check, ChevronRight, Cloud, KeyRound, Monitor, ShieldAlert, X,
} from "lucide-react";
import { fetchLocalModels, updateLLMConfig } from "../services/api";
import { localAddressError, localPresets } from "../services/modelConnection";
import { studioRequest, type Catalog } from "../services/studio";
import {
  awaitSetup, mainRole, setupConnection, setupPayload, setupRole, SetupTimeout, validateConnection,
  type ConnectionDraft, type Service, type SetupChoice,
} from "../services/welcomeSetup";
import { orbitThumbnail } from "./orbit/orbit";
import "./WelcomeSetup.css";

const steps = ["voice", "choose", "connect", "role"] as const;
type Step = typeof steps[number];
type Props = {
  base: string;
  onFinish: (connected: boolean, roleChanged: boolean) => void;
  voice?: React.ReactNode;
  voiceOnly?: boolean;
};
const choices = [
  { id: "api", icon: Cloud, name: "云端 API", label: "推荐", detail: "使用 Gemini、Grok 等服务商的 API 密钥。" },
  { id: "local", icon: Monitor, name: "本地模型", label: "", detail: "连接本机运行的 Ollama、LM Studio 或 llama.cpp。" },
  { id: "cliproxy", icon: ShieldAlert, name: "CLIProxy", label: "高风险", detail: "仅适合已自行部署代理、了解账号与隐私风险的用户。" },
] as const;

const titles: Record<SetupChoice, string> = {
  api: "接入云端 API", local: "连接本地模型", cliproxy: "使用 CLIProxy",
};
const labels = { voice: "录制声纹", choose: "选择方式", connect: "配置模型", role: "设置角色" };

export function WelcomeSetup(props: Props) {
  if (props.voiceOnly && !props.voice) return null;
  return <SetupDialog key={props.voiceOnly ? "voice" : "welcome"} {...props} />;
}

function SetupDialog({ base, onFinish, voice, voiceOnly }: Props) {
  // Keep the original numbering once the parent removes the voice module.
  const [progress] = useState(() => voice ? steps : steps.slice(1));
  const [step, setStep] = useState<Step>(progress[0]);
  const [draft, setDraft] = useState(() => setupConnection("gemini"));
  const [configured, setConfigured] = useState(false);
  const [models, setModels] = useState<string[]>([]);
  const [catalog, setCatalog] = useState<Catalog>();
  const [address, setAddress] = useState("");
  const [persona, setPersona] = useState("");
  const [applying, setApplying] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState("");
  const [hint, setHint] = useState("");
  const lookup = useRef<AbortController | null>(null);
  const shell = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const problem = useRef<HTMLParagraphElement>(null);
  const choice = draft.service === "cliproxy" || draft.service === "local" ? draft.service : "api";
  const owner = catalog && mainRole(catalog);
  const canSkip = step !== "voice" && !applying;

  function cancelScan() {
    lookup.current?.abort();
    lookup.current = null;
  }

  React.useLayoutEffect(() => {
    if (!voice && step === "voice") setStep("choose");
  }, [voice, step]);
  useEffect(() => {
    const dialog = shell.current!;
    dialog.showModal();
    return () => { cancelScan(); dialog.close(); };
  }, []);
  useEffect(() => {
    heading.current?.focus({ preventScroll: true });
    heading.current?.closest("main")?.scrollTo(0, 0);
  }, [step]);
  useEffect(() => {
    if (error) problem.current?.scrollIntoView({ block: "nearest" });
  }, [error]);

  function finish(changed = false) {
    cancelScan();
    onFinish(configured, changed);
  }
  function update(changes: Partial<ConnectionDraft>) {
    setDraft(prev => ({ ...prev, ...changes }));
    setError("");
  }
  function select(service: Service, url?: string) {
    cancelScan();
    setScanning(false);
    setModels([]);
    setHint("");
    setError("");
    setDraft(setupConnection(service, url));
    setStep("connect");
  }
  function back() {
    cancelScan();
    setScanning(false);
    setDraft(setupConnection("gemini"));
    setError("");
    setStep("choose");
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
      const rows = await awaitSetup(fetchLocalModels(base, draft.base_url.trim(), draft.api_key, controller.signal));
      if (controller.signal.aborted) return;
      setModels(rows);
      if (rows.length === 1) update({ model: rows[0] });
      setHint(rows.length === 0 ? "还没有可用模型。先加载模型，或手动填写名称。" :
        rows.length === 1 ? "已填入本机模型。" : "从下方列表选一个模型。");
    } catch (cause) {
      if (!controller.signal.aborted) {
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
      const profile = mainRole(data);
      setCatalog(data);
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
      await awaitSetup(updateLLMConfig(base, setupPayload(draft)));
    } catch (cause) {
      setError(cause instanceof SetupTimeout
        ? "暂时还没收到结果。可以先关闭向导，稍后到「设置 & API」确认连接设置。"
        : "应用失败。请核对服务地址、模型名和密钥，再试一次。");
      setApplying(false);
      return;
    }
    setConfigured(true);
    setDraft(setupConnection("gemini"));
    await readRole();
  }

  async function save() {
    if (!owner) { finish(); return; }
    let profile;
    try {
      profile = setupRole(owner, address, persona);
    } catch {
      setError("请检查称呼和角色设定。称呼限一行，最多 24 个字。");
      return;
    }
    if (!profile) { finish(); return; }
    setApplying(true);
    setError("");
    try {
      await awaitSetup(studioRequest(base, "/save", { profile, activate: true }));
      finish(true);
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
      onCancel={e => { e.preventDefault(); if (canSkip) finish(); }}>
      <aside>
        <div className="setup-brand">
          <svg width="32" height="32" viewBox="0 0 32 32" fill="none" aria-hidden="true">
            <path fill="currentColor" d="M14 3C16 13 17 15 27 17C17 19 16 21 14 31C12 21 11 19 1 17C11 15 12 13 14 3Z"/>
            <path fill="#f1ac73" d="M26 0Q27 5 32 6Q27 7 26 12Q25 7 20 6Q25 5 26 0Z"/>
            <path fill="#fff" d="M14 12Q15 16 18 17Q15 18 14 22Q13 18 10 17Q13 16 14 12Z"/>
          </svg>
          {language() === "zh" ? <>极其猫 <span>Gemini-chan</span></> : language() === "ja" ? "とてもねこ" : "Gemini-chan"}
        </div>
        <div className="setup-hero" aria-hidden="true">
          <div className="setup-portrait">
            <img src={orbitThumbnail} alt="" draggable={false} />
          </div>
        </div>
        {!voiceOnly && <ol className="setup-progress" aria-label={t("设置进度")}>
          {progress.map((id, index) =>
            <li key={id} aria-current={step === id ? "step" : undefined}>
              <span>0{index + 1}</span>{t(labels[id])}
            </li>)}
        </ol>}
      </aside>
      <section>
        <header>
          {step === "connect" && <button type="button" data-setup-back disabled={applying} onClick={back}>
            <ArrowLeft size={17} />{t("重新选择")}</button>}
          <div className="setup-language"><LanguagePicker compact /></div>
          {step !== "voice" && <button type="button" data-setup-skip disabled={!canSkip} onClick={() => finish()}
            aria-label={t(step === "role" ? "沿用现有角色设定" : "稍后设置")}>
            {t(step === "role" ? "沿用现有设定" : "稍后设置")} <X size={17} />
          </button>}
        </header>
        <main data-service={step === "connect" ? choice : undefined}>
          <h1 ref={heading} tabIndex={-1} id="setup-title">
            {t(step === "voice" ? "先让她记住你的声音" : step === "choose" ? "想用哪种方式聊天？"
              : step === "connect" ? titles[choice] : "想让我怎么称呼你？")}
            {step === "voice" && <small>{t("可选")}</small>}
          </h1>
          {step === "voice" && <>
            <p>{t("不录声纹也能开麦。录好后，她能更好地区分你和视频里或身边的其他声音。")}</p>
            {voice}
          </>}
          {step === "choose" && <>
            <p>{t("聊天需要连接模型。还没准备好，可以先体验桌宠。")}</p>
            <div className="setup-options">
              {choices.map(({ id, name, icon: Icon, label, detail }) =>
                <button key={id} data-setup-kind={id} onClick={() => select(id === "api" ? "gemini" : id)}>
                  <span className="setup-icon"><Icon size={23}/></span>
                  <span><strong>{t(name)}{label && <small>{t(label)}</small>}</strong>{t(detail)}</span>
                  <ChevronRight size={19} />
                </button>)}
            </div>
            <button className="setup-link" type="button" onClick={() => void readRole()}>
              {t("暂不连接，先设置角色")} <ArrowRight size={16} />
            </button>
          </>}
          {step === "connect" && <>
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
              <label>{t(choice === "api" ? "API 密钥" : choice === "local" ? "本机密钥（选填）" : "代理密钥（选填）")}
                <input data-setup-key type="password" value={draft.api_key} autoComplete="new-password" spellCheck={false}
                  placeholder={t(choice === "api" ? "粘贴你的 API Key" : choice === "local" ? "服务未设置密钥时留空" : "只填代理访问密钥，请勿输入账号密码")}
                  onChange={e => { setHint(""); setModels([]); update({ api_key: e.target.value }); }} />
              </label>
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
              {models.length > 1 && <select aria-label={t("已加载的本地模型")} value={models.includes(draft.model) ? draft.model : ""}
                onChange={e => update({ model: e.target.value })}>
                <option value="" disabled>{t("选择本地模型")}</option>
                {models.map(name => <option key={name} value={name}>{name}</option>)}
              </select>}
              {hint && <p role="status">{t(hint)}</p>}
            </fieldset>
            <p className="setup-footnote"><KeyRound size={16}/><span>{t("连接设置仅本次有效。退出后需重新连接。")} {t(choice === "cliproxy" ? "代理仅用于前台对话。" : "后台任务默认关闭。")}</span></p>
          </>}
          {step === "role" && <>
            <p>{t(configured ? "已应用连接设置，发送第一条消息时才会尝试对话。" : "可以先问「现在几点了？」。想聊天时再去「设置 & API」连接模型。")}</p>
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
            {!catalog && !applying && <button className="setup-link" onClick={() => void readRole()}>{t("重新读取角色")}</button>}
          </>}
          {error && <p role="alert" ref={problem}>{t(error)}</p>}
          {(step === "connect" || step === "role") && <button type="button" className="setup-continue" data-setup-next
            disabled={applying || scanning || (step === "connect" && choice === "cliproxy" && !draft.acknowledged)}
            onClick={() => void (step === "connect" ? connect() : save())}>
            {t(applying ? "正在应用…" : step === "connect" ? "应用并继续" : configured ? "开始聊天" : "进入桌面")}
            {step === "role" ? <Check size={18}/> : <ArrowRight size={18}/>}
          </button>}
        </main>
      </section>
    </dialog>
  );
}
