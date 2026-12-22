import { t } from "../i18n";
import React, { useEffect, useImperativeHandle, useRef, useState } from "react";
import * as PIXI from "pixi.js";
import type { Live2DModel } from "pixi-live2d-display-lipsyncpatch/cubism4";
import { OrbitPreview } from "./orbit/OrbitPreview";
import { hasCore, isOrbit } from "./orbit/orbit";
import { AlertCircle, Loader2 } from "lucide-react";
import { resolveBackendUrl } from "../services/config";
import { adaptCubism, attachStarCat } from "../services/starCat";
import { attachGrokLipSync } from "../services/grokLipSync";
import { modelFigure, type Figure } from "../services/modelPortrait";
import { canvasCrop, frameTransform, insideFrame, visibleFraction, type Framing } from "../services/framing";
import type { Outfit } from "../services/studio";
import "./CharacterStudio.css";

export interface PreviewActions {
  expression(index: number): void;
  motion(group: string): void;
  look?(x: number, y: number): void;
  figure?(): Figure | void;
  // Home only. The live copy speaks along with the pet it stands in for.
  speak?(value: number | string | undefined, text: string, voiced: boolean): void;
  lip?(value: number): void;
  quiet?(): void;
  ponder?(on: boolean): void;
}

export type PreviewProps = {
  base: string;
  model: Outfit;
  models: Outfit[];
  framing: Framing;
  thumbnails: Record<string, string>;
  onThumbnail: (name: string, image: string) => void;
  onReady: (name: string, ready: boolean) => void;
};

function fit(model: Live2DModel, holder: HTMLDivElement, fraction: number) {
  const { clientWidth: width, clientHeight: height } = holder;
  const { scale, anchorY } = frameTransform(Math.min(
    width * fraction / model.internalModel.width, height / model.internalModel.height), fraction);
  model.anchor.set(.5, anchorY);
  model.scale.set(scale);
  model.position.set(width / 2, height / 2);
  const canvas = holder.querySelector("canvas");
  if (canvas) canvas.style.clipPath = canvasCrop(fraction, model.y + scale * model.internalModel.height * anchorY);
}

// Use the same WebGL context for the contact sheet and the interactive preview.
const StudioPreview = React.forwardRef<PreviewActions, PreviewProps>(function StudioPreview(
  { base, model, models, framing, thumbnails, onThumbnail, onReady }, ref
) {
  const holder = useRef<HTMLDivElement>(null);
  const pending = useRef(Promise.resolve());
  const renderer = useRef<PIXI.Application | null>(null);
  const live = useRef<Live2DModel | null>(null);
  const fraction = useRef(1);
  const actor = useRef<ReturnType<typeof attachStarCat> | null>(null);
  const grok = useRef<ReturnType<typeof attachGrokLipSync>>(null);
  const mouth = useRef<number>();
  const pondering = useRef(false);
  const [state, setState] = useState("loading");
  const [failure, setFailure] = useState("");
  const images = useRef(thumbnails);
  images.current = thumbnails;
  const click = useRef<PreviewActions>({
    expression(i) {
      if (actor.current) actor.current.expression(i, true);
      else void live.current?.expression(i).catch(() => {});
    },
    motion(g) {
      if (actor.current) actor.current.preview(g);
      else void live.current?.motion(g, undefined, 3).catch(() => {});
    },
    look(x, y) { live.current?.focus(x, y); },
    figure: () => modelFigure(renderer.current, live.current),
    speak(value, text, voiced) {
      mouth.current = 0;
      grok.current?.(voiced);
      if (actor.current) actor.current.line(value, text, voiced, false);
      else if (value !== undefined) void live.current?.expression(value).catch(() => {});
    },
    lip(value) { mouth.current = value; actor.current?.lip(value); },
    quiet() { mouth.current = 0; grok.current?.(false); actor.current?.quiet(); },
    ponder(on) { pondering.current = on; },
  });
  useImperativeHandle(ref, () => click.current, []);

  useEffect(() => {
    const el = holder.current!;
    const app = new PIXI.Application({ width: el.clientWidth, height: el.clientHeight,
      resolution: Math.min(2, devicePixelRatio || 1), autoDensity: true, antialias: true, backgroundAlpha: 0 });
    app.ticker.maxFPS = 30;
    renderer.current = app;
    app.ticker.add(() => {
      // Until someone lets her speak this is a preview, and stays manual.
      if (mouth.current === undefined || !live.current) return;
      if (actor.current) { actor.current.activity(pondering.current, false, false); return; }
      if (grok.current) return;
      const core = (live.current.internalModel as unknown as { coreModel?: { setParameterValueById?(id: string, value: number): void } }).coreModel;
      core?.setParameterValueById?.("ParamMouthOpenY", mouth.current);
    });
    el.appendChild(app.view as HTMLCanvasElement);
    const observer = new ResizeObserver(() => {
      if (!el.clientWidth || !el.clientHeight) return;
      app.renderer.resize(el.clientWidth, el.clientHeight);
      if (live.current) fit(live.current, el, fraction.current);
    });
    observer.observe(el);
    return () => {
      observer.disconnect();
      if (live.current) {
        app.stage.removeChild(live.current);
        live.current.destroy();
        live.current = null;
      }
      renderer.current = null;
      app.destroy(true, { children: false, texture: false, baseTexture: false });
    };
  }, []);

  useEffect(() => {
    fraction.current = visibleFraction(model, framing);
    if (live.current && holder.current) fit(live.current, holder.current, fraction.current);
  }, [model.name, model.url, framing]);

  useEffect(() => {
    const app = renderer.current!;
    let disposed = false;
    const load = async (item: Outfit, autoUpdate: boolean) => {
      const { Live2DModel, MotionPreloadStrategy } = await import("pixi-live2d-display-lipsyncpatch/cubism4");
      return Live2DModel.from(resolveBackendUrl(base, item.url),
        { autoInteract: false, autoUpdate, ticker: app.ticker, motionPreload: MotionPreloadStrategy.NONE,
          idleMotionGroup: autoUpdate ? item.idleMotionGroupName || "Idle" : "__preview_only__" });
    };

    function snapshot(m: Live2DModel, item: Outfit) {
      if (images.current[item.name]) return;
      const canvas = document.createElement("canvas");
      canvas.width = 220;
      canvas.height = 200;
      const layer = new PIXI.Container();
      const view = app.view as HTMLCanvasElement;
      const w = app.screen.width, h = app.screen.height;
      const size = Math.min(w, h);
      // Frame the head and shoulders, leaving a little room above the hair.
      const scale = Math.min(size * 1.22 / m.internalModel.width, size * 1.88 / m.internalModel.height);
      m.anchor.set(.5, 0);
      m.position.set(w / 2, size * .025);
      m.scale.set(scale);
      layer.addChild(m);
      try {
        app.renderer.render(layer);
        const source = size * view.width / w;
        canvas.getContext("2d")!.drawImage(view, (view.width - source) / 2, 0, source, source * 10 / 11,
          0, 0, canvas.width, canvas.height);
        onThumbnail(item.name, canvas.toDataURL("image/png"));
      } finally {
        layer.removeChild(m);
        layer.destroy();
      }
    }

    async function show() {
      setState("loading");
      // Allocate the miniatures before the live rig so a large thumbnail cannot
      // invalidate the active preview's own vertices on first open.
      await contactSheet();
      if (disposed) return;
      const m = await load(model, true);
      if (disposed) {
        try { adaptCubism(m); } finally { m.destroy(); }
        return;
      }
      live.current = m;
      const core = adaptCubism(m);
      if (model.reactionProfile === "starcat" && model.expressionOverrides?.length === 14)
        actor.current = attachStarCat(m, core, model);
      else if (model.name === "GrokChan") grok.current = attachGrokLipSync(m, core, () => mouth.current ?? 0);
      snapshot(m, model);
      fit(m, holder.current!, fraction.current);
      app.stage.addChild(m);
      app.render();
      setState("ready");
      onReady(model.name, true);
    }
    async function contactSheet() {
      for (const other of models.slice(0, 12)) {
        if (disposed) return;
        if (isOrbit(other) || other.name === model.name || images.current[other.name]) continue;
        let miniature: Live2DModel | undefined;
        try {
          miniature = await load(other, false);
          adaptCubism(miniature);
          if (disposed) return;
          snapshot(miniature, other);
          app.render();
        } catch { /* Leave an icon for a missing model. Its own preview explains the error. */ }
        finally { miniature?.destroy(); }
      }
    }
    // Finish an in-flight Core allocation before starting the next selection.
    // Rapid carousel clicks skip work for all superseded selections.
    pending.current = pending.current.then(() => disposed ? undefined : show()).catch((error) => {
      if (disposed) return;
      console.warn("Preview failed", String(error));
      setFailure(String(error).includes("离屏合成") ? "此模型使用了暂不支持的离屏合成" : "预览失败，请检查模型版本与纹理");
      setState("error");
      onReady(model.name, false);
    });
    return () => {
      disposed = true;
      actor.current = null;
      grok.current = null;
      const current = live.current;
      if (current) {
        current.parent?.removeChild(current);
        current.destroy();
        live.current = null;
      }
    };
  }, [base, model.name, model.url]);

  return <>
    <div className="cs-pixi" ref={holder} onPointerMove={e => {
      const b = e.currentTarget.getBoundingClientRect();
      live.current?.focus(e.clientX - b.left, e.clientY - b.top);
    }} onClick={e => {
      const m = live.current;
      if (!m || state !== "ready") return;
      const b = e.currentTarget.getBoundingClientRect(), box = m.getBounds();
      const u = (e.clientX - b.left - box.x) / box.width;
      const v = (e.clientY - b.top - box.y) / box.height;
      if (!insideFrame(u, v, fraction.current)) return;
      if (actor.current) {
        const zone = actor.current.hit(u, v);
        if (zone) actor.current.touch(zone);
      } else {
        const head = v < (model.name === "GrokChan" ? .27 : .4);
        const g = model.touch ? model.touch[head ? "head" : "body"] : head ? "TapHead" : "TapBody";
        if (g && model.motions.includes(g)) click.current.motion(g);
        const index = model.emotionMap?.[head ? "joy" : "surprise"];
        if (index !== undefined) click.current.expression(index);
      }
    }} />
    {state !== "ready" && <div className="cs-preview-state" role="status">
      {state === "loading" ? <><Loader2 className="cs-spin" size={21}/>{t("正在加载立绘")}</> : <><AlertCircle size={21}/>{t(failure)}</>}
    </div>}
  </>;
});

// This entry runs only in the isolated studio document. It has no API socket,
// microphone or desktop lifecycle. Teardown also drops partially loaded models.
export function StudioPreviewPage() {
  const [request, setRequest] = useState<Pick<PreviewProps, "base" | "model" | "models" | "framing">>();
  const actions = useRef<PreviewActions>(null);
  const thumbnails = useRef<Record<string, string>>({});
  useEffect(() => {
    function receive(event: MessageEvent) {
      // A console in its own window is run by the page that opened it.
      if (!event.source || (event.source !== window.parent && event.source !== window.parent.opener)) return;
      const message = event.data;
      switch (message?.type) {
        case "load": setRequest({ base: message.base, model: message.model, models: message.models, framing: message.framing }); break;
        case "expression": actions.current?.expression(message.index); break;
        case "motion": actions.current?.motion(message.group); break;
        case "figure": window.parent.postMessage({ type: "figure", figure: actions.current?.figure?.() }, "*"); break;
        case "speak": actions.current?.speak?.(message.value, String(message.text), !!message.voiced); break;
        case "lip": if (Number.isFinite(message.value)) actions.current?.lip?.(message.value); break;
        case "quiet": actions.current?.quiet?.(); break;
        case "ponder": actions.current?.ponder?.(!!message.on); break;
        case "look": if (Number.isFinite(message.x) && Number.isFinite(message.y)) actions.current?.look?.(message.x, message.y); break;
      }
    }
    function key(event: KeyboardEvent) {
      if (event.key === "Escape" && !event.isComposing) window.parent.postMessage({ type: "escape" }, "*");
    }
    window.addEventListener("message", receive);
    window.addEventListener("keydown", key);
    window.parent.postMessage({ type: "studio-loaded" }, "*");
    return () => {
      window.removeEventListener("message", receive);
      window.removeEventListener("keydown", key);
    };
  }, []);

  const Preview = isOrbit(request?.model) || !hasCore() ? OrbitPreview : StudioPreview;
  return request && <div className="cs-isolated">
    <Preview ref={actions} {...request} thumbnails={thumbnails.current}
      onReady={(name, ready) => window.parent.postMessage({ type: "ready", name, ready }, "*")}
      onThumbnail={(name, image) => {
        thumbnails.current[name] = image;
        window.parent.postMessage({ type: "thumbnail", name, image }, "*");
      }} />
  </div>;
}
