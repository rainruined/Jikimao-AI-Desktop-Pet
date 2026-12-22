import { useEffect, useRef, useState } from "react";
import { Save, ShieldAlert, WandSparkles } from "lucide-react";
import { roleDisplayName, t } from "../i18n";
import type { LLMConfigInfo } from "../types/pet";
import { fetchLLMConfig, fetchLocalModels, RoleChanged, updateLLMConfig } from "../services/api";
import {
  changeDestination, connectionKind, editConnection, invalidConnectionHint, localAddressError, localPresets,
  matchesKey, modelPayload, supportsGrokDual, validateModelSettings, type ModelDraft,
} from "../services/modelConnection";
import { awaitSetup, SetupTimeout } from "../services/welcomeSetup";
import { CloudModelPresets } from "./CloudModelPresets";
import { ProviderGuide } from "./ProviderGuide";

interface Props {
  base: string;
  watching: boolean;
  expectedRoleId?: string;
  enrolling: boolean;
  onOpenSetup?: () => void;
  onApplied: () => void;
  onRoleChanged: () => void;
}

// The panel remounts this editor when the character changes. Keep typed keys
// and consent inside it, never in shared preferences or browser storage.
export function ConnectionSettings({ base, enrolling, watching, onOpenSetup, onApplied, onRoleChanged, expectedRoleId }: Props) {
  const portable = Boolean(window.petApi?.localPort);
  const [current, setCurrent] = useState<LLMConfigInfo>();
  const [draft, setDraft] = useState<ModelDraft>();
  const [retry, setRetry] = useState(0);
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
    if (expectedRoleId === "") return;
    active.current = true;
    const controller = new AbortController();
    // The form always belongs to the character on the desktop. A reply for
    // anyone else is a conflict, not another editor.
    void awaitSetup(fetchLLMConfig(base, controller.signal, expectedRoleId, expectedRoleId)).then(config => {
      if (!controller.signal.aborted) showConfig(config);
    }).catch(error => {
      if (!controller.signal.aborted) {
        controller.abort();
        setProblem(error instanceof RoleChanged
          ? "角色或连接设置已变化，请刷新后再编辑。"
          : "读不到聊天设置。请等桌宠连接后，点击右上角的刷新按钮。");
      }
    });
    return () => {
      active.current = false;
      controller.abort();
      lookup.current?.abort();
    };
  }, [base, expectedRoleId, retry]);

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
      const names = await awaitSetup(fetchLocalModels(base, draft.base_url.trim(), draft.api_key, controller.signal, draft.role_id, draft));
      if (controller.signal.aborted) return;
      setCatalog(names);
      if (names.length === 1) update({model: names[0]});
      setHint(names.length === 0 ? "服务未列出可用模型。先加载模型，或手动填写名称。" :
        names.length === 1 ? "已填入本机模型。" : "请选择一个已加载的模型。");
    } catch (error) {
      if (!controller.signal.aborted) {
        if (error instanceof RoleChanged) { onRoleChanged(); return; }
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
      if (!active.current) return;
      if (error instanceof RoleChanged) { onRoleChanged(); return; }
      setProblem(error instanceof SetupTimeout
        ? "还没收到结果。请稍后点击右上角的刷新按钮，确认当前设置。"
        : "未能应用设置。请检查服务地址、模型名和密钥，再试一次。");
    } finally {
      setApplying(false);
    }
  }

  const guide = onOpenSetup && current && <button type="button" className="ghost-btn" data-open-setup disabled={applying || enrolling}
    onClick={onOpenSetup}><WandSparkles size={15}/>{t("重新打开设置向导")}</button>;
  if (!draft || !current || current.invalid_connection) return (
    <div className="panel-card connection-card">
      {current?.invalid_connection ? <p role="alert">{t(invalidConnectionHint)}</p> :
        problem ? <><p role="alert">{t(problem)}</p><button type="button" className="ghost-btn" onClick={() => {
          setProblem(""); setRetry(n => n + 1);
        }}>{t("刷新")}</button></> : <p role="status">{t("正在读取聊天设置…")}</p>}
      {guide}
    </div>
  );

  const local = draft.local_model;
  const kind = connectionKind(draft.base_url, local);
  const proxy = kind === "cliproxy";
  const direct = kind === "gemini" || kind === "grok" || kind === "deepseek";
  const hasKey = matchesKey(draft, current);
  const supportsRemember = current.role_id && current.can_remember_key && !proxy;
  const configured = !current.needs_key && !current.needs_proxy_ack && (current.local_model || current.api_key_masked ||
    connectionKind(current.base_url, false) === "cliproxy" || (!portable && connectionKind(current.base_url, false) === "custom"));
  return <div className="panel-card connection-card" data-role-connection={current.role_id} data-writing={applying || reading}
    data-unsaved={JSON.stringify(draft) !== JSON.stringify(editConnection(current))}>
    {(portable || current.needs_key) && !configured && direct && <div className="local-welcome">
      <strong>{t("还没有密钥？")}</strong>
      <p>{t("可以先用本机体验打个招呼、问问时间，或选择已在电脑上运行的模型。")}</p>
    </div>}
    {configured && !current.role_name && <p className="connection-current">{t("当前设置")} <strong>{current.model}</strong></p>}
    <label className="field-row">
      {t("连接方式")}
      <select data-connection-kind className="select-input" disabled={applying} value={kind}
        onChange={e => select(e.target.value)}>
        <option value="gemini">{t("Gemini 直连")}</option>
        <option value="grok">{t("xAI Grok 直连")}</option>
        <option value="deepseek">DeepSeek</option>
        <option value="custom">{t("其他 OpenAI 兼容接口")}</option>
        <option value="local">{t("本机部署 · OpenAI 兼容")}</option>
        <option value="cliproxy">{t("CLIProxy · 高风险")}</option>
      </select>
    </label>

    {proxy && (
      <section className="connection-warning" aria-label={t("CLIProxy 风险与免责声明")}>
        <strong><ShieldAlert size={17} />{t("高风险 · CLIProxy 免责声明")}</strong>
        {current.needs_proxy_ack && <p role="status">{t("代理已暂停。每次重启后，请重新确认再使用。")}</p>}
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
            <button key={name} type="button" className="chip-btn" disabled={applying}
              title={url} aria-pressed={draft.base_url === url} onClick={() => select("local", url)}>
              {name}
            </button>
          ))}
        </div>
      </div>
    )}

    {direct || proxy ? (
      <div className="connection-host">
        {proxy && <span>{t("请先启动本机代理，后台模型任务保持关闭。")}</span>}
        <code aria-label={t("服务地址")}>{draft.base_url}</code>
        {direct && <ProviderGuide key={kind} kind={kind} watching={watching} disabled={applying} />}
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
        onChange={e => { resetCatalog(); update({api_key: e.target.value,
          remember_key: hasKey || e.target.value.trim() ? draft.remember_key : false}); }}
        placeholder={hasKey ? t("留空沿用当前密钥") : proxy ? t("代理访问密钥") : local ? t("未设置密钥时留空") : t("粘贴服务商提供的 API Key")} />
      {proxy && <small>{t("仅填代理密钥，勿填账号密码或令牌")}</small>}
      {current.needs_key && !proxy && !direct && !draft.api_key.trim() && current.base_url === draft.base_url &&
        <small role="status">{t("连接已暂停。请填入这个角色的密钥，或选择其他连接方式。")}</small>}
      {hasKey && !draft.api_key.trim() && current.key_storage === "installed" ?
        <small>{t("使用这个角色原有的安装配置。")}</small> :
        (portable || current.role_id) && (!local || hasKey || draft.api_key.trim()) && !(supportsRemember && draft.remember_key) &&
          <small>{t("密钥仅在本次运行期间使用，退出后不保存。")}</small>}
      {!current.role_id && !portable && window.petApi?.previewMode && <small>{t("开发预览仅本次生效。")}</small>}
    </label>
    {supportsRemember && (!local || hasKey || draft.api_key.trim()) && (
      <label className="connection-check">
        <input data-remember-key type="checkbox" checked={Boolean(draft.remember_key)} disabled={applying}
          onChange={e => update({remember_key: e.target.checked})} />
        {t("仅为这个角色记住密钥，用当前 Windows 账户加密保存")}
      </label>
    )}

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
      <input data-chat-model value={draft.model} disabled={applying || reading} spellCheck={false}
        onChange={e => update({model: e.target.value})}
        placeholder={local ? t("手填模型名，或从上方列表选择") : t("服务提供的模型名称")} />
    </label>
    {(kind === "gemini" || kind === "deepseek") && <CloudModelPresets deepseek={kind === "deepseek"}
      value={draft.model} onPick={model => update({model})} disabled={applying} />}
    {supportsGrokDual(draft) && (
      <label className="connection-check grok-dual">
        <input data-grok-dual type="checkbox" checked={draft.grok_dual} disabled={applying}
          onChange={e => update({grok_dual: e.target.checked})} />
        <span>
          <strong>{t("Grok 双模型")}</strong>
          <small>{t("文字和语音闲聊用 4.3（无思考），看图、联网和操作电脑用 4.7（低思考）。关闭后统一用 4.7。")}</small>
        </span>
      </label>
    )}

    {kind === "grok" && (
      <label className="connection-check grok-voice">
        <input data-grok-voice type="checkbox" checked={draft.grok_voice} disabled={applying}
          onChange={e => update({grok_voice: e.target.checked})} />
        <span>
          <strong>{t("用 Grok Voice 3.0 识别麦克风语音")}</strong>
          <small>{t("开启后，语音片段会发给 xAI 并单独计费。角色沿用原声线，识别失败时改用本机识别。")}</small>
        </span>
      </label>
    )}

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

    <footer className="connection-commit">
      {problem && <p role="alert">{t(problem)}</p>}
      {notice && <p className="connection-saved" role="status">{t(notice)}</p>}
      <div>
        {guide}
        <button type="button" data-apply-connection className="primary-btn" disabled={applying || reading || (proxy && !draft.cliproxy_acknowledged)}
          onClick={() => void save()}>
          <Save size={15} />
          {applying ? t("正在应用…") : proxy ? t("确认使用 CLIProxy") : current.role_name
            ? t("保存 {0} 的连接", roleDisplayName(current.role_id, current.role_name)) : local ? t("应用本机模型") : t("应用 API 设置")}
        </button>
      </div>
    </footer>
  </div>;
}
