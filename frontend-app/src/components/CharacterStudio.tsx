import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertCircle, ArrowRight, Check, ChevronLeft, ChevronRight, Clapperboard,
  FolderOpen, Heart, ImagePlus, KeyRound, Loader2, LockKeyhole, Plus, RotateCcw, Shirt, Smile, Sparkles,
  Radio, Star, Trash2, Upload, UserRound, X, ZoomIn, ZoomOut,
} from "lucide-react";
import { StudioFrame } from "./StudioFrame";
import { FramingPicker } from "./FramingPicker";
import { ThemeSwatches } from "./CompanionHome";
import { StarDial } from "./StarDial";
import { useHost } from "./host";
import { useTheme } from "./useCompanion";
import { canFrame } from "../services/framing";
import { chooseTheme, spareTheme, type KnownRole, type ThemeChoice } from "../services/companion";
import type { Subject } from "../services/consoleView";
import { coreHint, hasCore, isOrbit, orbitThumbnail } from "./orbit/orbit";
import type { PreviewActions } from "./StudioPreview";
import { starFaces, starMotions } from "../services/starCat";
import { outfitLabel as rawOutfitLabel } from "../services/outfits";
import {
  bindingFor, defaultAddressFor, emotionLabels, moveTo, newRole, pickLive2D, roleDraft, roleForSave, starterOutfits,
  studioRequest, unassignedOutfits, wardrobeFor,
  type Binding, type Catalog, type Outfit, type Role,
} from "../services/studio";
import { roleDisplayName, t } from "../i18n";
import "./CharacterStudio.css";

const panels = [
  { id: "profile", text: "角色设定", icon: UserRound },
  { id: "closet", text: "立绘衣橱", icon: Shirt },
  { id: "motion", text: "表情动作", icon: Smile },
] as const;
const examples = [
  { icon: Radio, label: "深夜电台", text: "你主持一档深夜电台，我是今晚唯一的听众。先听我讲完，再挑一个小细节接话。偶尔给我们今晚的故事起个节目名。" },
  { icon: Clapperboard, label: "观影损友", text: "我们从小一起看电影。你最擅长一本正经地吐槽穿帮镜头，从来不剧透。我说今天很累时，你会把笑话留到明天。" },
  { icon: Star, label: "天文社长", text: "你是天文社的社长，说起星星就两眼放光。我们约好每年一起看流星雨。聊到我许过的愿望时，轻轻问一句最近怎么样了。" },
] as const;
type Page = typeof panels[number]["id"];
type Props = {
  guardRef: React.MutableRefObject<((leave: () => void) => void) | null>;
  base: string;
  onClose(): void;
  // A newcomer was not on the desktop before. She arrives with this save.
  onApply(outfit?: Outfit, newcomer?: KnownRole): void;
  create?: boolean;
  initialRole?: string;
  justActivated?: string;
  onSubject?(subject?: Subject): void;
  onConfigureConnection?(): void;
  onRosterChange?(): void;
  onDelete?(role: KnownRole): void;
  rosterRevision?: number;
};
type Notice = string | { text: string; name: string };
const savedNotice = "角色已保存，桌面上的角色保持不变。";
const createdNotice = "已保存「{0}」，可从左上角切换。";
const activationNotice = "已启用。设置 API 后即可聊天。";
const repairNotice = "立绘或设定不完整。补全并保存后即可启用。";
const generic: Record<string, string> = { TapHead: "摸头", TapBody: "戳身体", Idle: "待机", ExpressionDemo: "表情展示" };
const grokMotions: Record<string, string> = {
  ...generic, Summon: "红月召斧", Dismiss: "收斧", AxeShow: "展示战斧", Phone: "看手机", Peace: "比耶",
};
const errorText = (e: unknown) => e instanceof Error ? e.message : "操作失败，请重试。";

function errorLabel(message: string) {
  const missing = /^缺失或不支持的运行文件 (.+)$/.exec(message);
  if (missing) return t("缺失或不支持的运行文件 {0}", missing[1]);
  return message === "Failed to fetch" ? t("请连接本机桌面服务。") : t(message);
}

function isBuiltIn(item: Outfit) {
  return !item.imported && (isOrbit(item) || item.name === "jikimao" || item.name === "StarCat_Reactions" ||
    (item.name === "GrokChan" && item.url === "/live2d-models/GrokChan/GrokChan.model3.json"));
}

function outfitLabel(item: Outfit) {
  const label = rawOutfitLabel(item);
  return isBuiltIn(item) ? t(label) : label;
}

// The studio has no character picker of its own. It works on whoever is on the
// desktop, on a new profile, or on someone who needs repair before she can come.
export function CharacterStudio({ base, onClose, onApply, onConfigureConnection, onSubject, onRosterChange, create: startNew, initialRole,
  justActivated, guardRef, onDelete, rosterRevision = 0 }: Props) {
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
  const [notice, setNotice] = useState<Notice>("");
  const [discard, setDiscard] = useState<{ proceed: () => void; connectionName?: string } | null>(null);
  const [draftTheme, setDraftTheme] = useState<ThemeChoice>("auto");
  const [attempt, setAttempt] = useState(0);
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const [example, setExample] = useState<string>();
  const host = useHost();
  const modal = useRef<HTMLDivElement>(null);
  const connectionLink = useRef<HTMLButtonElement>(null);
  const nameField = useRef<HTMLInputElement>(null);
  const personaField = useRef<HTMLTextAreaElement>(null);
  const starterButton = useRef<HTMLButtonElement>(null);
  const preview = useRef<PreviewActions>(null);
  const changedRigs = useRef(new Set<string>());
  const original = data?.roles.find(r => r.id === role?.id);
  const owner = role?.id === data?.owner;
  const savedName = original && roleDisplayName(original.id, original.name);
  const displayName = role && roleDisplayName(role.id, role.name);
  const [apiBefore, apiAfter] = t("为 {0} 设置 API").split("{0}");
  const active = role?.id === data?.active;
  const kind = !role || !data || active ? undefined : role.id ? "away" : "draft";
  const { palette: savedPalette } = useTheme(role?.id ?? "");
  const draftPalette = draftTheme === "auto" ? spareTheme(data?.roles.map(r => r.id) ?? []) : draftTheme;
  const palette = kind === "draft" ? draftPalette : savedPalette;
  const subjectName = kind && role ? role.id ? role.name : role.name.trim() : "";
  const editable = typeof data?.default_persona === "string" && typeof data?.default_address === "string";
  const defaultAddress = data && role && defaultAddressFor(data, role.id);
  const canImport = hasCore();
  const wardrobeAction = t(canImport ? "去衣橱选择或导入" : "查看衣橱");
  const ordered = React.useMemo(() => wardrobeFor(data?.models ?? [], role?.models ?? []), [data?.models, role?.models]);
  const unassigned = data && role ? unassignedOutfits(data, role).filter(item => canImport || isOrbit(item)) : [];
  const model = ordered.find(m => m.name === view);
  const selectedModel = ordered.find(m => m.name === role?.selected);
  // A previously saved copy of the built-in template and its blank override
  // are equivalent. Opening API settings must not flag either as an edit.
  const dirty = data && role && (original
    ? JSON.stringify(roleForSave(data, original)) !== JSON.stringify(roleForSave(data, role))
    : !!(role.name.trim() || role.persona.trim() || role.address_as?.trim() || role.models.length));
  const rigDirty = binding && model && JSON.stringify(bindingFor(model)) !== JSON.stringify(binding);
  const suggestConnection = notice === activationNotice && !dirty && !rigDirty && !error;
  const selected = role?.selected === view;
  const wearing = active && original?.selected === view;
  const star = !model?.imported && model?.reactionProfile === "starcat";
  const builtIn = model && isBuiltIn(model);
  const starters = data && role ? starterOutfits(data.models, role, canImport) : [];
  const draftName = role && !role.id ? role.name.trim().toLowerCase() : "";
  const nameTaken = !!draftName && data?.roles.some(other => other.name.toLowerCase() === draftName);
  const nextStep = !role || role.id ? undefined : !draftName || nameTaken ? "name" : !role.persona.trim() ? "persona"
    : !selectedModel ? "outfit" : ready[selectedModel.name] === false ? "failed"
    : !ready[selectedModel.name] ? "loading" : undefined;
  const saveDisabled = !!busy || !!rigDirty || !!nextStep || !selectedModel || !ready[selectedModel.name];
  function motionLabel(group: string) {
    if (!group) return t("默认动作");
    const labels = star ? starMotions : builtIn && model?.name === "GrokChan" ? grokMotions : generic;
    if (Object.hasOwn(labels, group)) return t(labels[group]);
    return builtIn ? t(group) : group;
  }
  const onReady = useCallback((key: string, ok: boolean) => setReady(prev => ({ ...prev, [key]: ok })), []);
  const onThumbnail = useCallback((key: string, src: string) => setThumbs(prev => ({ ...prev, [key]: src })), []);

  function inspect(item?: Outfit) {
    setView(item?.name ?? "");
    setBinding(item ? bindingFor(item) : undefined);
    setZoom(false);
    setNotice("");
    setError("");
  }
  // Cards and arrows both choose what Save will apply. Only "Link only"
  // previews a different outfit without replacing the current selection.
  function selectOutfit(item: Outfit) {
    if (!role || (selected && view === item.name)) return;
    guard(() => {
      if (view !== item.name) setReady({});
      setRole({ ...role, selected: item.name });
      inspect(item);
    }, false);
  }
  function unlinkOutfit() {
    if (!role || !model) return;
    const remaining = ordered.filter(item => item.name !== model.name);
    const fallback = remaining.find(item => item.name === role.selected)
      ?? remaining.find(item => item.name === original?.selected) ?? remaining[0];
    if (!fallback) return;
    setRole({ ...role, models: role.models.filter(name => name !== model.name), selected: fallback.name });
    inspect(fallback);
  }
  function choose(db: Catalog, next: Role) {
    const items = wardrobeFor(db.models, next.models);
    const current = items.find(m => m.name === next.selected) ?? items[0];
    // Saving the same role keeps its preview mounted, so it won't report ready a second time.
    if (role?.id !== next.id) {
      setReady({});
      setThumbs({});
    }
    setExample(undefined);
    setRole(roleDraft(db, { ...next, selected: current?.name ?? "" }));
    inspect(current);
  }
  function guard(callback: () => void, leaveRole = true, connectionName?: string) {
    if (busy) return;
    if (rigDirty || (leaveRole && dirty)) setDiscard({ proceed: callback, connectionName });
    else callback();
  }
  React.useLayoutEffect(() => {
    guardRef.current = leave => { if (!discard) guard(leave); };
    return () => { guardRef.current = null; };
  });
  React.useLayoutEffect(() => {
    if (suggestConnection && !busy) connectionLink.current?.scrollIntoView({ block: "nearest" });
  }, [suggestConnection, busy]);
  // The rail, the colours and the header follow the character being edited.
  useEffect(() => {
    onSubject?.(kind && role ? { id: role.id, name: subjectName, kind, palette } : undefined);
  }, [kind, role?.id, subjectName, palette]);
  useEffect(() => () => onSubject?.(undefined), []);
  function close() { guard(onClose); }
  function begin(db: Catalog) {
    choose(db, newRole());
    setDraftTheme("auto");
    setPage("profile");
  }
  function create() { if (data) guard(() => begin(data)); }
  function abandon() {
    const current = data?.roles.find(r => r.id === data.active);
    if (data && current) guard(() => { choose(data, current); setPage("closet"); });
  }
  function chooseStarter(item: Outfit) {
    if (!role || busy || !starters.includes(item) || role.selected === item.name) return;
    setRole({ ...role, selected: item.name, models: [item.name] });
    setReady({});
    inspect(item);
  }
  function fillExample(label: string, text: string) {
    if (!role || role.id || busy || (role.persona.trim() && !example)) return;
    setRole({ ...role, persona: t(text) });
    setExample(label);
    setError("");
    setNotice("");
    personaField.current?.focus();
  }
  useEffect(() => {
    let alive = true;
    setError("");
    modal.current?.focus();
    void studioRequest<Catalog>(base).then(db => {
      if (!alive) return;
      if (!db.roles.length) throw Error("暂无可用的角色或立绘。");
      setData(db);
      const current = db.roles.find(r => r.id === db.active);
      const asked = db.roles.find(r => r.id === initialRole);
      if (startNew) return begin(db);
      choose(db, asked || current || db.roles[0]);
      if (asked && asked.id !== db.active) setNotice(repairNotice);
      if (justActivated && current?.id === justActivated) setNotice(activationNotice);
    }).catch(e => { if (alive) setError(errorText(e)); });
    return () => { alive = false; };
  }, [base, attempt, justActivated]);

  // Someone was deleted or came back while this page is open. Take over the list
  // and the free outfits, and leave whatever is being edited alone.
  const knownRoster = useRef(rosterRevision);
  useEffect(() => {
    if (knownRoster.current === rosterRevision) return;
    knownRoster.current = rosterRevision;
    let alive = true;
    void studioRequest<Catalog>(base).then(db => {
      if (alive) setData(last => last && { ...last, roles: db.roles, models: db.models });
    }).catch(() => { /* The next visit reads it again. */ });
    return () => { alive = false; };
  }, [base, rosterRevision]);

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
        if (controls.length && (!target?.contains(host.document.activeElement) || host.document.activeElement === modal.current ||
          host.document.activeElement === controls[e.shiftKey ? 0 : controls.length - 1])) {
          e.preventDefault();
          controls[e.shiftKey ? controls.length - 1 : 0].focus();
        }
      }
    };
    host.addEventListener("keydown", key, true);
    return () => host.removeEventListener("keydown", key, true);
  });

  async function run(message: string, action: () => Promise<void>) {
    setError(""); setNotice(""); setBusy(message);
    try { await action(); } catch (e) { setError(errorText(e)); }
    finally { setBusy(""); }
  }
  function importModel(folder: boolean) {
    if (!role || !data) return;
    guard(() => void run("正在导入立绘…", async () => {
      const picked = await pickLive2D(base, folder);
      if (!picked) return;
      const { item, reused } = picked;
      setData({ ...data, models: [item, ...data.models.filter(m => m.name !== item.name)] });
      inspect(item);
      setRole(moveTo(role, item.name));
      const shared = reused && data.roles.some(other => other.id !== role.id && other.models.includes(item.name));
      setNotice(shared ? "这套立绘也在其他角色的衣橱里。修改表情或动作绑定会影响所有使用它的角色。"
        : reused ? "已复用相同立绘，应用后会穿上这套。" : "已存入本机衣橱，应用后会穿上这套。");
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
    if (!selectedModel || !ready[selectedModel.name]) {
      setPage("closet"); setError("请先在衣橱导入或选择一套可用的立绘。"); return;
    }
    await run(activate ? "正在切换角色…" : "正在保存…", async () => {
      const saved = await studioRequest<Role>(base, "/save", { profile: roleForSave(data, role), activate });
      // She keeps the colour that was on screen while she was being written.
      if (!role.id) chooseTheme(saved.id, draftPalette);
      if (activate) {
        const clothingOnly = active && original?.name === saved.name && original.persona === saved.persona &&
          original.address_as === saved.address_as && !changedRigs.current.has(saved.selected);
        onApply(clothingOnly ? ordered.find(m => m.name === saved.selected) : undefined,
          active ? undefined : { id: saved.id, name: saved.name });
        return;
      }
      const roles = role.id ? data.roles.map(r => r.id === saved.id ? saved : r) : [...data.roles, saved];
      const updated = { ...data, roles };
      setData(updated);
      onRosterChange?.();
      const current = roles.find(r => r.id === data.active);
      if (role.id || !current) { choose(updated, saved); setNotice(savedNotice); return; }
      // Someone saved for later does not take over the console. Go back to the
      // character on the desktop, and say where to find the new one.
      choose(updated, current);
      setPage("closet");
      setNotice({ text: createdNotice, name: saved.name });
    });
  }
  function saveRig() {
    if (!model || !binding || binding.model !== model.name || !data) return;
    void run("正在保存绑定…", async () => {
      const next = await studioRequest<Outfit>(base, "/bindings", binding);
      setData({ ...data, models: data.models.map(m => m.name === next.name ? next : m) });
      changedRigs.current.add(next.name);
      setBinding(bindingFor(next)); setNotice("已保存这套立绘的绑定，应用角色后在桌面生效。");
    });
  }
  const browse = (dir: number) => {
    if (ordered.length < 2) return;
    const i = ordered.findIndex(m => m.name === view);
    selectOutfit(ordered[(i + dir + ordered.length) % ordered.length]);
  };
  const chooseTab = (tab: Page) => {
    if (tab !== page) guard(() => {
      if (model) setBinding(bindingFor(model));
      setPage(tab); setError(""); setNotice("");
    }, false);
  };
  function showNextStep() {
    if (nextStep === "name" || nextStep === "persona") {
      chooseTab("profile");
      requestAnimationFrame(() => (nextStep === "name" ? nameField : personaField).current?.focus());
    } else if (selectedModel && ready[selectedModel.name] === false) {
      inspect(selectedModel);
      setReady({});
      setPreviewAttempt(n => n + 1);
    } else {
      chooseTab("closet");
      requestAnimationFrame(() => (starterButton.current ??
        modal.current?.querySelector<HTMLElement>(".cs-import button, .cs-import summary, .cs-unassigned summary"))?.focus());
    }
  }
  const starterOptions = <div className="cs-starters" role="group" aria-label={t("选择内置立绘")}>
    {starters.map((item, i) => <button key={item.name} ref={i === 0 ? starterButton : undefined}
      type="button" data-starter={item.name} disabled={!!busy} aria-pressed={role?.selected === item.name}
      onClick={() => chooseStarter(item)}>
      {role?.selected === item.name && <Check size={14} aria-hidden="true"/>}{outfitLabel(item)}
    </button>)}
  </div>;
  return <div className="cs-window" role="region" aria-label={t("角色工坊")} ref={modal} tabIndex={-1} data-studio-role={role?.id} data-kind={kind}>
      {!role || !data ? <div className="cs-empty" role="status">
        {error ? <><AlertCircle/>{errorLabel(error)}<button onClick={() => setAttempt(a=>a+1)}>{t("重试")}</button></> : <><Loader2 className="cs-spin"/>{t("正在打开衣橱…")}</>}
      </div> : <div className="cs-main">
        <div className={"cs-stage" + (zoom ? " is-zoom" : "")}>
          <div className="her-sky" aria-hidden="true"><StarDial role={role.id || "new"} clock={false}/></div><div className="cs-platform"/>
          {!model ? <div className={"cs-no-outfit" + (starters.length ? " has-starters" : "")}>
            <Shirt size={36} strokeWidth={1.4} aria-hidden="true"/>
            {starters.length ? <>
              <h2>{t("先用内置立绘")}</h2>
              <span>{t("共用外观，设定、记忆和模型连接各自保存。")}</span>
              {starterOptions}
            </> : <h2>{t("这个角色还没有立绘")}</h2>}
            {page !== "closet" && <button onClick={() => chooseTab("closet")}>{wardrobeAction}</button>}
          </div> : <>
          <StudioFrame key={role.id + ":" + previewAttempt} ref={preview} base={base} model={model} models={ordered}
            onReady={onReady} onThumbnail={onThumbnail}/>
          {/* Framing updates the desktop immediately. A new draft can only zoom its own preview. */}
          {role.id && canFrame(model) ? <FramingPicker model={model} compact disabled={!ready[view] || !!busy}/> :
          <button className="cs-icon cs-zoom" onClick={() => setZoom(!zoom)} aria-label={t(zoom ? "全身预览" : "放大预览")}>
            {zoom ? <ZoomOut size={18}/> : <ZoomIn size={18}/>}
          </button>}
          <div className="cs-caption">
            {ordered.length > 1 && <button className="cs-icon" aria-label={t("上一套")} onClick={() => browse(-1)}><ChevronLeft size={17}/></button>}
            <b>{outfitLabel(model)}</b>
            {ordered.length > 1 && <button className="cs-icon" aria-label={t("下一套")} onClick={() => browse(1)}><ChevronRight size={17}/></button>}
          </div>
          </>}
        </div>
        <div className="cs-editor">
          <div className="cs-tabs">
            <nav aria-label={t("工坊页面")}>{panels.map(tab => <button key={tab.id} aria-pressed={page === tab.id}
              onClick={() => chooseTab(tab.id)}><tab.icon size={17}/>{t(tab.text)}</button>)}</nav>
            {kind ? <button type="button" className="cs-abandon" onClick={abandon} disabled={!!busy}><X size={15}/>{t(kind === "draft" ? "取消新建" : "返回")}</button> :
              <button type="button" className="cs-create" onClick={create} disabled={!!busy}><Plus size={16}/>{t("新建角色")}</button>}
          </div>
          <fieldset disabled={!!busy} className="cs-scroll" key={page}>
            {page === "closet" && <>
              <div className="cs-row"><h2>{t("我的立绘")} <small>{ordered.length}</small></h2>
                <span>{displayName || t("未命名")}</span></div>
              {model && <>
              {starters.length > 1 && <div className="cs-change-starter">
                <span>{t("更换内置立绘")}</span>{starterOptions}
              </div>}
              <div className="cs-cards">
                {ordered.map(m => {
                  const image = isOrbit(m) ? orbitThumbnail : thumbs[m.name];
                  const label = outfitLabel(m);
                  return <button key={m.name} type="button" className="cs-card" data-outfit={m.name}
                    aria-label={t("选择立绘") + " " + label} aria-pressed={role.selected === m.name}
                    data-preview={view === m.name} onClick={() => selectOutfit(m)}>
                    <span className="cs-photo">{image ? <img draggable="false" src={image} alt=""/> : <Shirt size={25}/>}
                      <span className="cs-badge">{role.selected === m.name ? <Star size={12} fill="currentColor"/> : <Check size={13}/>}</span>
                    </span><b>{label}</b>
                  </button>;
                })}
              </div>
              <div className="cs-model-line">
                <div><h3>{outfitLabel(model)}</h3><p>{t("{0} 个表情 · {1} 组动作", model.expressions.length, model.motions.length)}</p></div>
                {selected && ready[view] === false ? (role.id && <button type="button" className="cs-soft" onClick={showNextStep}>
                    <RotateCcw size={15}/>{t("重试预览")}</button>) :
                  selected ? <span className="cs-wearing" data-pending={!wearing} role="status">
                    {ready[view] === undefined ? <><Loader2 size={14} className="cs-spin"/>{t("正在加载立绘")}</> :
                      <><Star size={14} fill="currentColor"/>{t(wearing ? "正在穿着" : "应用后穿上")}</>}
                  </span> :
                  <button className="cs-soft" disabled={!ready[view]} onClick={() => selectOutfit(model)}>
                    <Shirt size={15}/>{t("穿上这套")}</button>}
                {ordered.length > 1 && !(owner && model.outfit?.group === "jikimao") &&
                  <button type="button" onClick={unlinkOutfit}>{t("解绑")}</button>}
              </div>
              </>}
              <div className="cs-import">
                <ImagePlus size={24}/>
                <div><h3>{t("导入 Live2D")}</h3>
                  {canImport ? <p>{t(".model3.json 或单套模型 ZIP")}</p>
                    : <details><summary>{t("如何启用导入")}</summary><p>{t(coreHint)}</p></details>}
                </div>
                {canImport && <>
                  <button className="cs-soft" onClick={() => importModel(false)}><Upload size={15}/>{t("选文件")}</button>
                  <button onClick={() => importModel(true)}><FolderOpen size={15}/>{t("文件夹")}</button>
                </>}
              </div>
              {unassigned.length > 0 && <details className="cs-unassigned" key={role.id}>
                <summary>{t("从未绑定的立绘中选择")} ({unassigned.length})</summary>
                {unassigned.map(item => <div key={item.name}>
                  <span>{outfitLabel(item)}</span>
                  <button className="cs-soft" onClick={() => { setRole(moveTo(role, item.name)); inspect(item); }}>
                    {t("绑定并穿上")}</button>
                  {selectedModel && <button disabled={!ready[selectedModel.name]} onClick={() => {
                    setRole({ ...role, models: [...role.models, item.name] });
                    inspect(item);
                  }}>{t("只绑定")}</button>}
                </div>)}
              </details>}
              <div className="cs-info"><Heart size={15}/>{t("同一角色可以换多套立绘，换装会保留对话和记忆。")}</div>
            </>}
            {page === "profile" && <>
              <div className="cs-row cs-profile-head">
                <h2>{owner ? displayName : t(role.id ? "编辑角色" : "创建角色")}</h2>
                {owner && editable && <button className="cs-soft" disabled={!role.address_as && role.persona === data.default_persona}
                  onClick={() => {
                    setRole({ ...role, address_as: "", persona: data.default_persona ?? "" });
                    setError(""); setNotice("已将称呼和设定恢复为默认草稿，保存后生效。");
                  }}><RotateCcw size={14}/>{t("恢复默认")}</button>}
                {original && !owner && onDelete && <button type="button" className="cs-delete" data-delete-current
                  onClick={() => onDelete({ id: original.id, name: original.name })}><Trash2 size={14}/>{t("删除角色")}</button>}
              </div>
              <div className="cs-names">
                {!owner && <label className="cs-label">{t("角色名")}
                  <input ref={nameField} maxLength={32} value={role.name} placeholder={t("例如，小雨")} autoFocus={!role.id}
                    aria-invalid={nameTaken || undefined} aria-describedby={nameTaken ? "cs-name-conflict" : undefined}
                    onChange={e => { setRole({ ...role, name: e.target.value }); setError(""); setNotice(""); }}/>
                  {nameTaken && <span id="cs-name-conflict" role="status">{t("这个名字已经有角色在用了。")}</span>}
                </label>}
                {editable && <label className="cs-label">{t("这个角色怎么称呼我")}
                  <input autoComplete="off" maxLength={24} value={role.address_as ?? ""}
                    placeholder={defaultAddress ? t("默认用「{0}」", defaultAddress) : t("留空沿用全局称呼")}
                    onChange={e => { setRole({ ...role, address_as: e.target.value }); setNotice(""); }}/>
                </label>}
              </div>
              {!editable && <div className="cs-info"><AlertCircle size={15}/>{t("请退出并重新启动新版极其猫，再编辑内置角色设定或专属称呼。")}</div>}
              {(editable || !owner) && <label className="cs-label">
                <span className="cs-prompt-label">{t("核心设定")}<small aria-hidden="true">{role.persona.length} / 6000</small></span>
                <textarea ref={personaField} rows={role.id ? 5 : 4} maxLength={6000} value={role.persona}
                  placeholder={t(owner ? "留空沿用原有设定。写下她的性格、说话习惯和你们的关系。"
                    : "比如，安静的天文社学姐，喜欢聊星星。一起看视频时只在精彩的地方轻声吐槽，从不剧透。")}
                  onChange={e => { setRole({ ...role, persona: e.target.value }); setExample(undefined); setError(""); setNotice(""); }}/>
              </label>}
              {!role.id && (!role.persona.trim() || example) && <div className="cs-examples">
                <span>{t("选一份设定试试，填入后可以修改。")}</span>
                <div role="group" aria-label={t("示例设定")}>
                  {examples.map(option => <button type="button" key={option.label} data-persona-example
                    aria-pressed={example === option.label} onClick={() => fillExample(option.label, option.text)}>
                    <option.icon size={14} aria-hidden="true"/>{t(option.label)}
                  </button>)}
                </div>
              </div>}
              <div className="cs-label cs-theme"><span>{t("主题色")}</span>
                <ThemeSwatches role={role.id} draft={role.id ? undefined : { choice: draftTheme, palette: draftPalette, pick: setDraftTheme }}/>
              </div>
              <button className="cs-role-link" onClick={() => chooseTab("closet")}><Shirt size={17}/>{t("选择立绘")}
                <span>{selectedModel ? t("{0} · 共 {1} 套", outfitLabel(selectedModel), ordered.length) : wardrobeAction}</span><ChevronRight size={16}/>
              </button>
              <div className="cs-info"><LockKeyhole size={15}/>{t("设定和专属称呼随角色保存，换装后继续沿用。称呼留空时跟随全局设置。私聊和一起看视频的记忆只属于这个角色。")}</div>
            </>}
            {page === "motion" && !model && <p>{t("请先在衣橱导入或选择一套可用的立绘。")}</p>}
            {page === "motion" && model && binding && <>
              <div className="cs-row"><h2>{t("试试表情和动作")}</h2><span>{outfitLabel(model)}</span></div>
              <p>{t("点按左侧立绘也能试互动，预览不会打断对话。")}{star && <> {t("点手挥手，碰星星看星光律动，点裙摆整理衣服。连续摸头、戳脸也有不同反应。")}</>}</p>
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
            {busy ? t(busy) : error ? errorLabel(error) : rigDirty ? t("更改尚未保存，请点「保存立绘绑定」。")
              : typeof notice === "string" ? t(notice) : t(notice.text, notice.name)}</div>}
          <footer>
            {active && original?.id && savedName && onConfigureConnection ?
              <button type="button" ref={connectionLink} className={"cs-api-link" + (suggestConnection ? " is-next" : "")}
                disabled={!!busy} data-studio-connection={original.id}
                title={t("为 {0} 设置 API", savedName)} aria-label={t("为 {0} 设置 API", savedName)}
                onClick={() => guard(() => onConfigureConnection(), true, original.name)}>
                <KeyRound size={15} aria-hidden="true"/>
                <span>{apiBefore}<bdi>{savedName}</bdi>{apiAfter}</span>
              </button> :
              nextStep === "loading" ? <span className="cs-foot-note cs-loading-starter" role="status">
                <Loader2 className="cs-spin" size={15}/>{t("正在加载立绘")}</span> :
              nextStep ? <button type="button" data-studio-next={nextStep} className="cs-next-step"
                disabled={!!busy || !!rigDirty} onClick={showNextStep}>
                {t(nameTaken ? "换个角色名" : nextStep === "name" ? "填写角色名" : nextStep === "persona" ? "填写核心设定"
                  : nextStep === "failed" ? "重试预览" : "选择立绘")}<ArrowRight size={15} aria-hidden="true"/>
              </button> :
              !role.id && onConfigureConnection ? <span className="cs-foot-note cs-api-hint">{t("启用后可设置 API。")}</span> :
              <span className="cs-foot-note">{t(active ? "当前角色" : role.id ? "未启用" : "新角色")} · {displayName || t("未命名")}</span>}
            {!active && <button disabled={saveDisabled} onClick={() => void save(false)}>{t("仅保存")}</button>}
            <button className="cs-primary" disabled={saveDisabled}
              onClick={() => void save(true)}>{t(active ? "保存并应用" : dirty || !role.id ? "保存并启用" : "启用角色")}<ArrowRight size={17}/></button>
          </footer>
        </div>
      </div>}
      {discard && <div className="cs-cover"><div className="cs-confirm" role="alertdialog" aria-label={t("放弃未保存的修改")}>
        <h2>{t("放弃未保存的修改？")}</h2><p>{discard.connectionName
          ? t("放弃后将打开 {0} 的 API 设置。想保留修改，请先回到工坊保存。", roleDisplayName(original?.id, discard.connectionName))
          : t("已导入的立绘仍保留在本机衣橱。")}</p>
        <div><button autoFocus onClick={() => setDiscard(null)}>{t("继续编辑")}</button>
          <button className="cs-primary" onClick={() => { setDiscard(null); discard.proceed(); }}>
            {t(discard.connectionName ? "放弃并设置 API" : "放弃修改")}
          </button></div>
      </div></div>}
  </div>;
}
