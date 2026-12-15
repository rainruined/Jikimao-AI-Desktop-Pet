import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle, ArrowRight, Check, ChevronDown, ChevronLeft, ChevronRight,
  FolderOpen, Heart, ImagePlus, Loader2, LockKeyhole, Plus, RotateCcw, Shirt, Smile, Sparkles,
  Star, Upload, UserRound, ZoomIn, ZoomOut,
} from "lucide-react";
import { StudioFrame } from "./StudioFrame";
import { coreHint, hasCore, isOrbit, orbitThumbnail } from "./orbit/orbit";
import type { PreviewActions } from "./StudioPreview";
import { starFaces, starMotions } from "../services/starCat";
import { outfitLabel as rawOutfitLabel, roleLabel } from "../services/outfits";
import { bindingFor, emotionLabels, moveTo, roleDraft, roleForSave, studioRequest, type Binding, type Catalog, type Outfit, type Role } from "../services/studio";
import { t } from "../i18n";
import "./CharacterStudio.css";

const panels = [
  { id: "profile", text: "角色设定", icon: UserRound },
  { id: "closet", text: "立绘衣橱", icon: Shirt },
  { id: "motion", text: "表情动作", icon: Smile },
] as const;
type Page = typeof panels[number]["id"];
type Props = { guardRef: React.MutableRefObject<((leave: () => void) => void) | null>; base: string; onClose(): void; onApply(outfit?: Outfit): void };
const generic: Record<string, string> = { TapHead: "摸头", TapBody: "戳身体", Idle: "待机", ExpressionDemo: "表情展示" };
const errorText = (e: unknown) => e instanceof Error ? e.message : "操作失败，请重试。";

function errorLabel(message: string) {
  const missing = /^缺失或不支持的运行文件 (.+)$/.exec(message);
  if (missing) return t("缺失或不支持的运行文件 {0}", missing[1]);
  return message === "Failed to fetch" ? t("请连接本机桌面服务。") : t(message);
}

function isBuiltIn(item: Outfit) {
  return !item.imported && (isOrbit(item) || item.name === "jikimao" || item.name === "StarCat_Reactions");
}

function outfitLabel(item: Outfit) {
  const label = rawOutfitLabel(item);
  return isBuiltIn(item) ? t(label) : label;
}

export function CharacterStudio({ base, onClose, onApply, guardRef }: Props) {
  const [data, setData] = useState<Catalog>();
  const [role, setRole] = useState<Role>();
  const [page, setPage] = useState<Page>("closet");
  const [view, setView] = useState("");
  const [zoom, setZoom] = useState(false);
  const [ready, setReady] = useState<Record<string, boolean>>({});
  const [thumbs, setThumbs] = useState<Record<string, string>>({});
  const [binding, setBinding] = useState<Binding>();
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [discard, setDiscard] = useState<(() => void) | null>(null);
  const [attempt, setAttempt] = useState(0);
  const modal = useRef<HTMLDivElement>(null);
  const preview = useRef<PreviewActions>(null);
  const changedRigs = useRef(new Set<string>());
  const original = data?.roles.find(r => r.id === role?.id);
  const owner = role?.id === data?.owner;
  const active = role?.id === data?.active;
  const editable = typeof data?.default_persona === "string" && typeof data?.default_address === "string";
  const model = data?.models.find(m => m.name === view);
  const selectedModel = data?.models.find(m => m.name === role?.selected);
  const dirty = data && role && JSON.stringify(original) !== JSON.stringify(roleForSave(data, role));
  const rigDirty = binding && model && JSON.stringify(bindingFor(model)) !== JSON.stringify(binding);
  const bound = role?.models.includes(view);
  const selected = role?.selected === view;
  const star = !model?.imported && model?.reactionProfile === "starcat";
  const builtIn = model && isBuiltIn(model);
  const canImport = hasCore();
  function motionLabel(group: string) {
    if (!group) return t("默认动作");
    const labels = star ? starMotions : generic;
    if (Object.hasOwn(labels, group)) return t(labels[group]);
    return builtIn ? t(group) : group;
  }
  const onReady = useCallback((key: string, ok: boolean) => setReady(prev => ({ ...prev, [key]: ok })), []);
  const onThumbnail = useCallback((key: string, src: string) => setThumbs(prev => ({ ...prev, [key]: src })), []);

  function inspect(item: Outfit) {
    setView(item.name);
    setBinding(bindingFor(item));
    setZoom(false);
    setNotice("");
    setError("");
  }
  function choose(db: Catalog, next: Role) {
    setRole(roleDraft(db, next));
    inspect(db.models.find(m => m.name === next.selected) || db.models[0]);
  }
  function guard(callback: () => void, leaveRole = true) {
    if (busy) return;
    if (rigDirty || (leaveRole && dirty)) setDiscard(() => callback);
    else callback();
  }
  React.useLayoutEffect(() => {
    guardRef.current = leave => { if (!discard) guard(leave); };
    return () => { guardRef.current = null; };
  });
  function close() { guard(onClose); }
  function create() {
    if (!data || !model) return;
    guard(() => {
      // A new character never silently inherits the default wardrobe.
      const explicit = !!model.imported || !bound;
      setRole({ id: "", name: "", persona: "", address_as: "", models: explicit ? [view] : [], selected: explicit ? view : "" });
      inspect(model);
      setPage("profile");
    });
  }
  useEffect(() => {
    let alive = true;
    setError("");
    modal.current?.focus();
    void studioRequest<Catalog>(base).then(db => {
      if (!alive) return;
      if (!db.models.length || !db.roles.length) throw Error("暂无可用的角色或立绘。");
      setData(db);
      choose(db, db.roles.find(r => r.id === db.active) || db.roles[0]);
    }).catch(e => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
  }, [base, attempt]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.isComposing) {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (discard) setDiscard(null);
        else close();
      }
      if (e.key === "Tab") {
        const target = modal.current?.querySelector(".cs-confirm") ?? modal.current?.closest(".console-shell") ?? modal.current;
        const controls = Array.from(target?.querySelectorAll<HTMLElement>("button:enabled, input:enabled, textarea:enabled, select:enabled") ?? []);
        if (controls.length && (!target?.contains(document.activeElement) || document.activeElement === modal.current ||
          document.activeElement === controls[e.shiftKey ? 0 : controls.length - 1])) {
          e.preventDefault();
          controls[e.shiftKey ? controls.length - 1 : 0].focus();
        }
      }
    };
    window.addEventListener("keydown", key, true);
    return () => window.removeEventListener("keydown", key, true);
  });

  async function run(message: string, action: () => Promise<void>) {
    setError(""); setNotice(""); setBusy(message);
    try { await action(); } catch (e) { setError(errorText(e)); }
    finally { setBusy(""); }
  }
  function importModel(folder: boolean) {
    if (!role || !data) return;
    guard(() => void run("正在导入立绘…", async () => {
      if (!window.petApi?.selectLive2D) throw Error("请从桌面快捷方式重新启动极其猫。");
      const path = await window.petApi.selectLive2D(folder);
      if (!path) return;
      const { item, reused } = await studioRequest<{ item: Outfit; reused: boolean }>(base, "/import", { path });
      setData({ ...data, models: [item, ...data.models.filter(m => m.name !== item.name)] });
      inspect(item);
      setRole(moveTo(role, item.name));
      setNotice(reused ? "已复用相同立绘，应用后会穿上这套。" : "已存入本机衣橱，应用后会穿上这套。");
    }), false);
  }
  async function save(activate: boolean) {
    if (!role || !data) return;
    if (!role.name.trim() || (!owner && !role.persona.trim())) {
      setPage("profile"); setError("请先写下角色名和核心设定。"); return;
    }
    if (/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(role.address_as ?? "")) {
      setPage("profile"); setError("称呼只能填一行，请去掉不可见的控制字符。"); return;
    }
    if (!role.selected || !ready[role.selected]) {
      setPage("closet"); setError("请在衣橱选择一套可用的立绘，点击「绑定并穿上」。"); return;
    }
    await run(activate ? "正在切换角色…" : "正在保存…", async () => {
      const saved = await studioRequest<Role>(base, "/save", { profile: roleForSave(data, role), activate });
      if (activate) {
        const clothingOnly = active && original?.name === saved.name && original.persona === saved.persona &&
          original.address_as === saved.address_as && !changedRigs.current.has(saved.selected);
        onApply(clothingOnly ? data.models.find(m => m.name === saved.selected) : undefined);
        return;
      }
      const roles = role.id ? data.roles.map(r => r.id === saved.id ? saved : r) : [...data.roles, saved];
      setData({ ...data, roles }); setRole(roleDraft(data, saved)); setNotice("角色已保存，桌面上的角色保持不变。");
    });
  }
  function saveRig() {
    if (!binding || !data) return;
    void run("正在保存绑定…", async () => {
      const next = await studioRequest<Outfit>(base, "/bindings", binding);
      setData({ ...data, models: data.models.map(m => m.name === next.name ? next : m) });
      changedRigs.current.add(next.name);
      setBinding(bindingFor(next)); setNotice("已保存这套立绘的绑定，应用角色后在桌面生效。");
    });
  }
  const browse = (dir: number) => {
    if (!data) return;
    const all = ordered, i = all.findIndex(m => m.name === view);
    guard(() => inspect(all[(i + dir + all.length) % all.length]), false);
  };
  const chooseTab = (tab: Page) => {
    if (tab !== page) guard(() => {
      if (model) setBinding(bindingFor(model));
      setPage(tab); setError(""); setNotice("");
    }, false);
  };
  const ordered = data && role ? [...data.models].sort((a,b) => {
    const rank = (m: Outfit) => role.models.includes(m.name) ? role.models.indexOf(m.name) : 999;
    return rank(a) - rank(b);
  }) : [];
  return <div className="cs-window" role="region" aria-label={t("角色工坊")} ref={modal} tabIndex={-1}>
      <header className="cs-header">
        <h1>{t("角色工坊")}</h1>
        {data && role && <>
          <label className="cs-picker"><span className="cs-dot"/><select disabled={!!busy} aria-label={t("选择角色")} value={role.id}
            onChange={e => {
              const r = data.roles.find(r => r.id === e.currentTarget.value);
              if (r) guard(() => choose(data, r));
            }}>
            {!role.id && <option value="">{t("新角色")}</option>}
            {data.roles.map(r => <option key={r.id} value={r.id}>{roleLabel(r.name, r.id === data.owner)}{r.id === data.active ? " · " + t("当前") : ""}</option>)}
          </select><ChevronDown size={15}/></label>
          <button className="cs-create" onClick={create} disabled={!!busy || !role.id}><Plus size={16}/>{t("新建角色")}</button>
        </>}

      </header>
      {!role || !data || !model ? <div className="cs-empty" role="status">
        {error ? <><AlertCircle/>{errorLabel(error)}<button onClick={() => setAttempt(a=>a+1)}>{t("重试")}</button></> : <><Loader2 className="cs-spin"/>{t("正在打开衣橱…")}</>}
      </div> : <div className="cs-main">
        <div className={"cs-stage" + (zoom ? " is-zoom" : "")}>
          <div className="cs-arch"/><div className="cs-platform"/>
          <Sparkles className="cs-glint glint-one" size={30}/><Sparkles className="cs-glint glint-two" size={20}/>
          <StudioFrame ref={preview} base={base} model={model} models={data.models}
            onReady={onReady} onThumbnail={onThumbnail}/>
          <span className="cs-live"><span className="cs-dot"/>{t("实时预览")}</span>
          <button className="cs-icon cs-zoom" onClick={() => setZoom(!zoom)} aria-label={t(zoom ? "全身预览" : "放大预览")}>
            {zoom ? <ZoomOut size={18}/> : <ZoomIn size={18}/>}
          </button>
          <div className="cs-caption">
            <button className="cs-icon" aria-label={t("上一套")} onClick={() => browse(-1)}><ChevronLeft size={17}/></button>
            <b>{outfitLabel(model)}</b>
            <button className="cs-icon" aria-label={t("下一套")} onClick={() => browse(1)}><ChevronRight size={17}/></button>
          </div>
        </div>
        <div className="cs-editor">
          <nav aria-label={t("工坊页面")}>{panels.map(tab => <button key={tab.id} aria-pressed={page === tab.id}
            onClick={() => chooseTab(tab.id)}><tab.icon size={17}/>{t(tab.text)}</button>)}</nav>
          <fieldset disabled={!!busy} className="cs-scroll" key={page}>
            {page === "closet" && <>
              <div className="cs-row"><h2>{t("我的立绘")} <small>{data.models.length}</small></h2>
                <span>{t("已绑定 {0} 套", role.models.length)}</span></div>
              <div className="cs-cards">
                {ordered.map(m => {
                  const isBound = role.models.includes(m.name);
                  const image = isOrbit(m) ? orbitThumbnail : thumbs[m.name];
                  const label = outfitLabel(m);
                  return <button key={m.name} className="cs-card" aria-label={t("预览{0}", label)}
                    aria-pressed={view === m.name} onClick={() => guard(() => inspect(m), false)}>
                    <span className="cs-photo">{image ? <img draggable="false" src={image} alt=""/> : <Shirt size={25}/>}
                      {isBound && <span className="cs-badge">{role.selected === m.name ? <Star size={12} fill="currentColor"/> : <Check size={13}/>}</span>}
                    </span><b>{label}</b>
                  </button>;
                })}
              </div>
              <div className="cs-model-line">
                <div><h3>{outfitLabel(model)}</h3><p>{t("{0} 个表情 · {1} 组动作", model.expressions.length, model.motions.length)}</p></div>
                {selected ? <span className="cs-wearing"><Star size={14} fill="currentColor"/>{t(active && original?.selected === view ? "正在穿着" : "应用后穿上")}</span> :
                  <button className="cs-soft" disabled={!ready[view]} onClick={() => { setRole(moveTo(role, view)); setError(""); }}>
                    <Shirt size={15}/>{t(bound ? "穿上这套" : "绑定并穿上")}</button>}
                {!bound && role.selected ? <button disabled={!ready[view]} onClick={() => setRole({ ...role, models: [...role.models, view] })}>{t("只绑定")}</button>
                  : bound && !selected && !(owner && model.outfit?.group === "jikimao") &&
                    <button onClick={() => setRole({ ...role, models: role.models.filter(k => k !== view) })}>{t("解绑")}</button>}
              </div>
              <div className="cs-import">
                <ImagePlus size={24}/>
                <div><h3>{t("导入 Live2D")}</h3><p>{t(canImport ? ".model3.json 或单套模型 ZIP" : coreHint)}</p></div>
                {canImport && <>
                  <button className="cs-soft" onClick={() => importModel(false)}><Upload size={15}/>{t("选文件")}</button>
                  <button onClick={() => importModel(true)}><FolderOpen size={15}/>{t("文件夹")}</button>
                </>}
              </div>
              <div className="cs-info"><Heart size={15}/>{t("同一角色可以换多套立绘，换装会保留对话和记忆。")}</div>
            </>}
            {page === "profile" && <>
              <div className="cs-row cs-profile-head">
                <h2>{owner ? roleLabel(role.name, owner) : t(role.id ? "编辑角色" : "创建角色")}</h2>
                {owner && editable && <button className="cs-soft" disabled={!role.address_as && role.persona === data.default_persona}
                  onClick={() => {
                    setRole({ ...role, address_as: "", persona: data.default_persona ?? "" });
                    setError(""); setNotice("已将称呼和设定恢复为默认草稿，保存后生效。");
                  }}><RotateCcw size={14}/>{t("恢复默认")}</button>}
              </div>
              <div className="cs-names">
                {!owner && <label className="cs-label">{t("角色名")}
                  <input maxLength={32} value={role.name} placeholder={t("给新伙伴取个名字")} autoFocus={!role.id}
                    onChange={e => setRole({ ...role, name: e.target.value })}/>
                </label>}
                {editable && <label className="cs-label">{t("这个角色怎么称呼我")}
                  <input autoComplete="off" maxLength={24} value={role.address_as ?? ""}
                    placeholder={data.default_address ? t("默认用「{0}」", data.default_address) : t("留空沿用全局称呼")}
                    onChange={e => { setRole({ ...role, address_as: e.target.value }); setNotice(""); }}/>
                </label>}
              </div>
              {!editable && <div className="cs-info"><AlertCircle size={15}/>{t("请退出并重新启动新版极其猫，再编辑内置角色设定或专属称呼。")}</div>}
              {(editable || !owner) && <label className="cs-label">
                <span className="cs-prompt-label">{t("核心设定")}<small aria-hidden="true">{role.persona.length} / 6000</small></span>
                <textarea rows={5} maxLength={6000} value={role.persona}
                  placeholder={t(owner ? "留空沿用原有设定。写下她的性格、说话习惯和你们的关系。"
                    : "比如，安静的天文社学姐，喜欢聊星星。一起看视频时只在精彩的地方轻声吐槽，从不剧透。")}
                  onChange={e => { setRole({ ...role, persona: e.target.value }); setNotice(""); }}/>
              </label>}
              <button className="cs-role-link" onClick={() => chooseTab("closet")}><Shirt size={17}/>{t("选择立绘")}
                <span>{selectedModel ? t("{0} · 共 {1} 套", outfitLabel(selectedModel), role.models.length) : t("去衣橱选择或导入")}</span><ChevronRight size={16}/>
              </button>
              <div className="cs-info"><LockKeyhole size={15}/>{t("设定和专属称呼随角色保存，换装后继续沿用。称呼留空时跟随全局设置。私聊和一起看视频的记忆只属于这个角色。")}</div>
            </>}
            {page === "motion" && binding && <>
              <div className="cs-row"><h2>{t("试试表情和动作")}</h2><span>{outfitLabel(model)}</span></div>
              <p>{t("点按左侧立绘也能试互动，预览不会打断对话。")}</p>
              <h3>{t("表情")}</h3>
              <div className="cs-chips">{model.expressions.map(({ index, name }) =>
                <button key={index} onClick={() => preview.current?.expression(index)}>{star && starFaces[index] ? t(starFaces[index]) : builtIn ? t(name) : name}</button>)}
                {!model.expressions.length && <p>{t("这套立绘没有附带表情。")}</p>}</div>
              <h3>{t("动作组")}</h3>
              <div className="cs-chips">{model.motions.map(g =>
                <button key={g} onClick={() => preview.current?.motion(g)}>{motionLabel(g)}</button>)}
                {!model.motions.length && <p>{t("这套立绘没有附带动作。")}</p>}</div>
              {model.imported && <>
                <div className="cs-row"><h2>{t("立绘绑定")}</h2><span>{t("对使用这套立绘的角色生效")}</span></div>
                <label className="cs-label">{t("显示名称")}<input maxLength={48} value={binding.label}
                  onChange={e => setBinding({ ...binding, label: e.target.value })}/></label>
                <div className="cs-bind-grid">
                  {(["head", "body"] as const).map(zone => <label key={zone}>{t(zone === "head" ? "摸头" : "戳身体")}
                    <select value={binding.touch[zone]} onChange={e => {
                      const group = e.target.value;
                      setBinding({ ...binding, touch: { ...binding.touch, [zone]: group } });
                      if (group) preview.current?.motion(group);
                    }}><option value="">{t("无动作")}</option>
                      {model.motions.filter(Boolean).map(g => <option key={g}>{g}</option>)}</select>
                  </label>)}
                  {model.expressions.length > 0 && Object.entries(emotionLabels).map(([key, label]) => <label key={key}>{t(label)}
                    <select value={binding.emotions[key] ?? ""} onChange={e => {
                      const emotions = { ...binding.emotions };
                      if (e.target.value === "") delete emotions[key];
                      else { emotions[key] = Number(e.target.value); preview.current?.expression(emotions[key]); }
                      setBinding({ ...binding, emotions });
                    }}><option value="">{t("无表情")}</option>
                      {model.expressions.map(ex => <option key={ex.index} value={ex.index}>{ex.name}</option>)}</select>
                  </label>)}
                </div>
                <button className="cs-soft" onClick={saveRig} disabled={!rigDirty || !binding.label.trim()}>{t("保存立绘绑定")}</button>
              </>}
            </>}
          </fieldset>
          {(busy || error || notice || rigDirty) && <div className={"cs-status" + (error ? " is-error" : "")} role="status">
            {busy ? <Loader2 className="cs-spin" size={16}/> : error ? <AlertCircle size={16}/> : <Sparkles size={16}/>}
            {busy ? t(busy) : error ? errorLabel(error) : t(rigDirty ? "更改尚未保存，请点「保存立绘绑定」。" : notice)}</div>}
          <footer>
            <span className="cs-foot-note">{t(active ? "当前角色" : role.id ? "切换到" : "新角色")} · {roleLabel(role.name, owner) || t("未命名")}</span>
            {!active && <button disabled={!!busy || !!rigDirty} onClick={() => void save(false)}>{t("仅保存")}</button>}
            <button className="cs-primary" disabled={!!busy || !!rigDirty}
              onClick={() => void save(true)}>{t(active ? "保存并应用" : dirty ? "保存并启用" : "启用角色")}<ArrowRight size={17}/></button>
          </footer>
        </div>
      </div>}
      {discard && <div className="cs-cover"><div className="cs-confirm" role="alertdialog" aria-label={t("放弃未保存的修改")}>
        <h2>{t("放弃未保存的修改？")}</h2><p>{t("已导入的立绘仍保留在本机衣橱。")}</p>
        <div><button autoFocus onClick={() => setDiscard(null)}>{t("继续编辑")}</button>
          <button className="cs-primary" onClick={() => { setDiscard(null); discard(); }}>{t("放弃修改")}</button></div>
      </div></div>}
  </div>;
}
