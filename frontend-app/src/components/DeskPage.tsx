import { useEffect, useState } from "react";
import { ChevronRight, CircleAlert, RotateCcw, Save, Shirt, Smile } from "lucide-react";
import { t } from "../i18n";
import { saveModelTransform } from "../services/api";
import type { Figure } from "../services/modelPortrait";
import { heights, heightShare, scaleFor, type Placement } from "../services/placement";
import { starFaces, starMotions } from "../services/starCat";
import { groupOutfits, outfitFor, outfitLabel, outfitMenuTitle } from "../services/outfits";
import type { ConfigFileItem, Live2DModelInfo, PetSettings } from "../types/pet";
import { FramingPicker } from "./FramingPicker";
import { useHost } from "./host";
import { MiniDesktop } from "./MiniDesktop";
import { MusicDanceSettings } from "./MusicDanceSettings";
import { workArea } from "../services/petViewport";
import "./DeskPage.css";

// Imported names and custom labels belong to the user, even when the text
// happens to match a translation key.
function builtInLabel(model: Live2DModelInfo | null | undefined, text: string) {
  return model && !model.imported && (model.name === "StarCat_Reactions" || model.name === "jikimao" ||
    (model.name === "GrokChan" && model.url === "/live2d-models/GrokChan/GrokChan.model3.json") ||
    (model.name === "jikimao_orbit" && model.url === "builtin:orbit")) ? t(text) : text;
}

type Props = {
  base: string;
  preview: boolean;
  activeModel: Live2DModelInfo | null;
  models: Live2DModelInfo[];
  modelReady: boolean;
  fallback?: "core" | "model";
  place: Placement;
  changingOutfit: boolean;
  settings: PetSettings;
  configFiles: ConfigFileItem[];
  currentConfName: string;
  getFigure: () => Figure | undefined;
  onPlace: (scale: number, x: number, y: number) => void;
  onReset: () => void;
  onDefaultSaved: (place: Placement) => void;
  onUpdateSettings: (next: PetSettings) => void;
  onChangeOutfit: (name: string) => Promise<boolean>;
  onSwitchCharacterConfig: (file: string) => void;
  onTestExpression: (idx: number) => void;
  onTestMotion: (group: string) => void;
  onStudio?: () => void;
  onToast: (message: string) => void;
};

export function DeskPage({ base, preview, activeModel, models, modelReady, fallback, place, changingOutfit, settings, configFiles,
  currentConfName, getFigure, onPlace, onReset, onDefaultSaved, onUpdateSettings, onChangeOutfit, onSwitchCharacterConfig,
  onTestExpression, onTestMotion, onStudio, onToast }: Props) {
  // Next to a console in its own window the pet shows every change at once.
  const covered = useHost() === window;
  const [figure, setFigure] = useState<{ key: string; value: Figure }>();
  const key = activeModel ? activeModel.name + "\n" + activeModel.url : "";
  useEffect(() => {
    if (!modelReady || !key) return;
    const frame = window.requestAnimationFrame(() => {
      const value = getFigure();
      if (value) setFigure({ key, value });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [modelReady, key]);
  const shown = modelReady && figure?.key === key ? figure.value : undefined;
  const share = shown && Math.round(heightShare(shown, place.scale, workArea()));

  const saveDefault = async () => {
    if (!activeModel?.name) return;
    try {
      await saveModelTransform(base, { name: activeModel.name, kScale: place.scale, initialXshift: place.x, initialYshift: place.y });
      onDefaultSaved(place);
      onToast(t("已保存为默认位置。"));
    } catch {
      onToast(t("保存失败，请检查后端连接"));
    }
  };

  return <div className="desk-page">
    {fallback ? <button className="desk-recovery ghost-btn" onClick={onStudio} disabled={!onStudio}>
      <CircleAlert size={16}/>{t("正在使用轻量立绘，去工坊检查原立绘")}<ChevronRight size={16}/></button> :
      <section className="panel-card desk-placement">
        <div className="desk-placement-head">
          <div>
            <h3 className="card-label">{t("大小和位置")}</h3>
            <p className="skin-desc">{t(covered ? "拖动调整位置，关闭控制台后生效。" : "拖动调整位置，桌面上同步移动。")}</p>
          </div>
          <FramingPicker model={activeModel} compact disabled={changingOutfit}/>
        </div>
        {shown && activeModel ? <MiniDesktop figure={shown} model={activeModel} place={place}
          onMove={next => onPlace(next.scale, next.x, next.y)}/> :
          <div className="mini-desktop" style={{ aspectRatio: "16/9" }}><span role="status">{t("正在加载立绘")}</span></div>}
        <div className="desk-size">
          <label className="slider-row">
            <span>{t("大小 {0}%", share ?? "—")}</span>
            <input type="range" data-desk-scale min={heights.min} max={heights.max} step={1} value={share ?? heights.min} disabled={!shown}
              onChange={e => shown && onPlace(scaleFor(shown, Number(e.target.value), workArea()), place.x, place.y)}/>
          </label>
          <div className="btn-row">
            <button className="ghost-btn" onClick={onReset}><RotateCcw size={15}/>{t("重置位置")}</button>
            <button className="ghost-btn" data-save-default onClick={() => void saveDefault()}><Save size={15}/>{t("保存为默认")}</button>
          </div>
        </div>
      </section>}

    <div className="desk-aside">
      <MusicDanceSettings settings={settings} onUpdateSettings={onUpdateSettings}/>
      {preview ? onStudio && <button type="button" className="panel-card desk-link" data-desk-studio onClick={onStudio}>
        <Smile size={18}/><span><b>{t("表情和动作")}</b><small>{t("在角色工坊中预览。")}</small></span><ChevronRight size={17}/>
      </button> : legacyOutfits()}
    </div>
  </div>;

  // The original desktop client has no studio. It keeps its outfit list and
  // its expression buttons here.
  function legacyOutfits() {
    const { menus, singles } = groupOutfits(models, activeModel?.name);
    const record = models.find(m => m.name === activeModel?.name) || activeModel || models[0] || null;
    const star = record?.reactionProfile === "starcat";
    const wear = async (name: string) => {
      const model = models.find(m => m.name === name);
      if (!model) return;
      try {
        if (!await onChangeOutfit(name)) return;
        const outfit = outfitFor(model);
        const label = outfit ? builtInLabel(model, outfit.label) : outfitLabel(model);
        onToast(t("已换上 {0}", outfit && menus.length > 1 && outfit.group !== "jikimao" ? outfit.title + " · " + label : label));
      } catch { onToast(t("换装失败，请稍后再试")); }
    };
    return <>
      {menus.map(menu => {
        const title = outfitMenuTitle(menu, menus.length, t("切换外观"));
        return <div className="panel-card outfit-card" key={menu.group} role="group" aria-label={title}>
          <div className="outfit-title"><Shirt size={15}/>{title}</div>
          <div className="outfit-choices">
            {menu.items.map(item => <button key={item.name} className="outfit-choice" aria-pressed={item.checked}
              disabled={changingOutfit} onClick={() => void wear(item.name)}>
              {builtInLabel(models.find(model => model.name === item.name), item.label)}</button>)}
          </div>
        </div>;
      })}
      {singles.length > 0 && <details className="other-skins" open={!menus.length || singles.some(m => m.name === activeModel?.name)}>
        <summary>{menus.length ? t("其他立绘") : t("Live2D 立绘")}</summary>
        <div className="skin-list">
          {singles.map(m => <button key={m.name} className="skin-item" aria-pressed={m.name === activeModel?.name}
            disabled={changingOutfit} onClick={() => void wear(m.name)}>
            <b>{builtInLabel(m, outfitLabel(m))}</b>{m.description && <small className="skin-desc">{m.description}</small>}</button>)}
        </div>
      </details>}
      {configFiles.length > 0 && <div className="panel-card">
        <div className="card-label">{t("角色人设配置（当前：{0}）", currentConfName || t("默认"))}</div>
        <div className="chip-grid">
          {configFiles.map(cfg => <button key={cfg.filename}
            className={"chip-btn" + (cfg.name === currentConfName || cfg.filename === currentConfName ? " active" : "")}
            onClick={() => {
              onSwitchCharacterConfig(cfg.filename);
              onToast(t("正在切换角色：{0}", cfg.name || cfg.filename));
            }}>{cfg.name || cfg.filename.replace(/\.ya?ml$/i, "")}</button>)}
        </div>
      </div>}
      {!!record?.expressions?.length && <div className="panel-card">
        <div className="card-label">{t("表情 & 动作预览")}</div>
        <div className="chip-grid">
          {record.expressions.map(ex => <button key={ex.index} className="chip-btn" onClick={() => onTestExpression(ex.index)}>
            {star && starFaces[ex.index] ? t(starFaces[ex.index]) : builtInLabel(record, ex.name)}</button>)}
          {star ? Object.entries(starMotions).filter(([group]) => !record.motionGroups || record.motionGroups.includes(group))
            .map(([group, label]) => <button key={group} className="chip-btn" onClick={() => onTestMotion(group)}>{t(label)}</button>) : <>
            <button className="chip-btn" onClick={() => onTestMotion("TapHead")}>{t("测试摸头动作")}</button>
            <button className="chip-btn" onClick={() => onTestMotion("TapBody")}>{t("测试戳身体动作")}</button>
          </>}
        </div>
      </div>}
    </>;
  }
}
