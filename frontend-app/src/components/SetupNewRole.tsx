import React, { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { ArrowRight, Check, FolderOpen, ImagePlus, RotateCcw, Upload } from "lucide-react";
import { t } from "../i18n";
import studioLabels from "../locales/studio";
import { chooseTheme, spareTheme, type KnownRole } from "../services/companion";
import { pickLive2D, studioRequest, type Catalog, type Outfit, type Role } from "../services/studio";
import { awaitSetup, newSetupProfile, setupNameTaken, SetupTimeout, suggestSetupName } from "../services/welcomeSetup";
import { coreHint, hasCore } from "./orbit/orbit";
import { StudioFrame } from "./StudioFrame";

type Props = {
  base: string;
  activeId: string;
  roles: KnownRole[];
  hero: HTMLDivElement | null;
  saving: boolean;
  onSaving: (busy: boolean) => void;
  onCreated: (id: string) => void;
};
const noThumbnails: Outfit[] = [];
const previewFailed = "预览失败，请检查模型版本与纹理";
const defaultPersona = "你是我的桌面伙伴。像朋友一样自然地聊天，先听我说完，再分享你的想法。";

// The import service has localized reasons for invalid archives and missing
// textures. Never display raw IPC errors, filesystem paths or server details.
function reason(error: unknown, fallback: string) {
  if (error instanceof SetupTimeout) return "暂时还没收到保存结果。可以先关闭向导，稍后去「角色工坊」确认。";
  if (!(error instanceof Error)) return fallback;
  if (error.message === "Failed to fetch") return "请连接本机桌面服务。";
  return Object.hasOwn(studioLabels, error.message) ? error.message : fallback;
}

export function SetupNewRole({ base, activeId, roles, hero, saving, onSaving, onCreated }: Props) {
  const [model, setModel] = useState<Outfit>();
  const [preview, setPreview] = useState<"loading" | "ready" | "failed">("loading");
  const [attempt, setAttempt] = useState(0);
  const [name, setName] = useState("");
  const [persona, setPersona] = useState("");
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState("");
  const nameEdited = useRef(false);
  const busy = useRef(false);
  const mounted = useRef(false);
  const problem = useRef<HTMLParagraphElement>(null);
  const taken = !!name.trim() && setupNameTaken(name, roles);
  const invalid = /[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(name);
  const enabled = !!model && preview === "ready" && !!name.trim() && !invalid && !taken && !saving && !picking;
  const available = hasCore();

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    if (error || preview === "failed") problem.current?.scrollIntoView({ block: "nearest" });
  }, [error, preview]);
  useEffect(() => {
    if (!model || preview !== "loading") return;
    const timeout = window.setTimeout(() => setPreview("failed"), 30000);
    return () => window.clearTimeout(timeout);
  }, [attempt, model, preview]);

  function retry() {
    setPreview("loading");
    setAttempt(n => n + 1);
    setError("");
  }
  const onReady = useCallback((key: string, ok: boolean) => {
    if (key === model?.name) setPreview(ok ? "ready" : "failed");
  }, [model]);

  async function pick(folder: boolean) {
    if (!available || busy.current) return;
    busy.current = true;
    setError("");
    setPicking(true);
    try {
      const picked = await pickLive2D(base, folder);
      if (!mounted.current || !picked) return; // Picker cancelled. Keep the previous draft.
      const item = picked.item;
      if (!item?.name || !item.url || !item.imported) throw Error();
      setModel(item);
      retry();
      if (!nameEdited.current || !name.trim()) {
        setName(suggestSetupName(item.label, roles, t("新角色")));
        nameEdited.current = false;
      }
    } catch (cause) {
      if (!mounted.current) return;
      setModel(undefined);
      setPreview("loading");
      setError(reason(cause, "无法读取模型，请检查导出格式、文件完整性和权限。"));
    } finally {
      busy.current = false;
      if (mounted.current) setPicking(false);
    }
  }

  async function create() {
    if (!model || !enabled || busy.current) return;
    busy.current = true;
    onSaving(true);
    setError("");
    try {
      const db = await awaitSetup(studioRequest<Catalog>(base));
      if (!mounted.current) return;
      if (db.active !== activeId) { setError("角色已切换，请重新设置连接。"); return; }
      if (setupNameTaken(name, db.roles)) { setError("这个名字已经有角色在用了。"); return; }
      if (!db.models.some(item => item.name === model.name && item.url === model.url && item.imported)) {
        setError("立绘文件已变化，请重新选择。");
        return;
      }
      const profile = newSetupProfile(name, persona, model.name, t(defaultPersona));
      const saved = await awaitSetup(studioRequest<Role>(base, "/save", { profile, activate: true }), 30000);
      if (!mounted.current) return;
      if (!saved?.id || saved.selected !== model.name || db.roles.some(r => r.id === saved.id)) throw Error();
      chooseTheme(saved.id, spareTheme(db.roles.map(r => r.id)));
      onCreated(saved.id);
    } catch (cause) {
      if (mounted.current) setError(reason(cause, "创建失败。请检查名字和立绘，再试一次。"));
    } finally {
      busy.current = false;
      if (mounted.current) onSaving(false);
    }
  }

  return <>
    {hero && createPortal(model && preview !== "failed"
      ? <StudioFrame key={attempt} base={base} model={model} models={noThumbnails}
          onReady={onReady} onThumbnail={() => {}}/>
      : <div className="setup-new-placeholder"><ImagePlus strokeWidth={1.35}/><span>Live2D</span></div>, hero)}
    <p>{t(model ? "取消新建后，立绘仍会留在本机衣橱。" : "为新角色单独保存对话、记忆和模型连接。")}</p>
    {!available ? <p role="alert">{t(coreHint)}</p> : <>
      <fieldset disabled={saving || picking} className="setup-new-fields">
        <div className="setup-import">
          {model || picking ? <div role="status" data-setup-preview={model && !picking ? preview : undefined}>
            {picking ? t("正在导入立绘…") : model && (preview === "ready"
              ? <><Check size={16}/><bdi>{model.label}</bdi></> : preview === "loading" ? t("正在加载立绘") : null)}
          </div> : <p>{t("选择 .model3.json 文件，或包含一套立绘的 ZIP 或文件夹。")}</p>}
          <div>
            <button type="button" data-setup-file onClick={() => void pick(false)}><Upload size={16}/>{t("选文件")}</button>
            <button type="button" data-setup-folder onClick={() => void pick(true)}><FolderOpen size={16}/>{t("文件夹")}</button>
          </div>
          {model && preview === "failed" && <button className="setup-link" type="button" onClick={retry}>
            <RotateCcw size={14}/>{t("重试预览")}</button>}
        </div>
        <label>{t("角色名")}
          <input data-setup-name autoComplete="off" maxLength={32} required value={name}
            aria-invalid={taken || invalid || undefined} placeholder={t("选好立绘后自动填写，可以修改")}
            onChange={e => { nameEdited.current = true; setName(e.target.value); setError(""); }}/>
          {(taken || invalid || (model && !name.trim())) && <small role="status">
            {t(taken ? "这个名字已经有角色在用了。" : invalid ? "换个角色名" : "填写角色名")}
          </small>}
        </label>
        <label>{t("角色设定（选填）")}
          <textarea data-setup-persona rows={3} maxLength={6000} value={persona} placeholder={t(defaultPersona)}
            onChange={e => { setPersona(e.target.value); setError(""); }}/>
        </label>
      </fieldset>
      <p className="setup-new-note">{t("留空则使用框内的默认设定，之后可在角色工坊修改。")}</p>
      {(error || preview === "failed") && <p role="alert" ref={problem}>{t(error || previewFailed)}</p>}
      <button className="setup-continue" type="button" disabled={!enabled} data-setup-create-save onClick={() => void create()}>
        {t(saving ? "正在保存…" : "创建并切换")} <ArrowRight size={18}/>
      </button>
    </>}
  </>;
}
