import { t } from "../i18n";
import React, { useEffect, useImperativeHandle, useRef, useState } from "react";
import * as PIXI from "pixi.js";
import type { Live2DModel } from "pixi-live2d-display-lipsyncpatch/cubism4";
import { OrbitPreview } from "./orbit/OrbitPreview";
import { hasCore, isOrbit } from "./orbit/orbit";
import { AlertCircle, Loader2 } from "lucide-react";
import { resolveBackendUrl } from "../services/config";
import { adaptCubism, attachStarCat } from "../services/starCat";
import type { Outfit } from "../services/studio";
import "./CharacterStudio.css";

export interface PreviewActions {
  expression(index: number): void;
  motion(group: string): void;
}

export type PreviewProps = {
  base: string;
  model: Outfit;
  models: Outfit[];
  thumbnails: Record<string, string>;
  onThumbnail: (name: string, image: string) => void;
  onReady: (name: string, ready: boolean) => void;
};

function fit(model: Live2DModel, width: number, height: number) {
  model.anchor.set(.5);
  model.scale.set(Math.min(width / model.internalModel.width, height / model.internalModel.height));
  model.position.set(width / 2, height / 2);
}

// Use the same WebGL context for the contact sheet and the interactive preview.
const StudioPreview = React.forwardRef<PreviewActions, PreviewProps>(function StudioPreview(
  { base, model, models, thumbnails, onThumbnail, onReady }, ref
) {
  const holder = useRef<HTMLDivElement>(null);
  const pending = useRef(Promise.resolve());
  const renderer = useRef<PIXI.Application | null>(null);
  const live = useRef<Live2DModel | null>(null);
  const actor = useRef<ReturnType<typeof attachStarCat> | null>(null);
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
  });
  useImperativeHandle(ref, () => click.current, []);

  useEffect(() => {
    const el = holder.current!;
    const app = new PIXI.Application({ width: el.clientWidth, height: el.clientHeight,
      resolution: Math.min(2, devicePixelRatio || 1), autoDensity: true, antialias: true, backgroundAlpha: 0 });
    app.ticker.maxFPS = 30;
    renderer.current = app;
    el.appendChild(app.view as HTMLCanvasElement);
    const observer = new ResizeObserver(() => {
      if (!el.clientWidth || !el.clientHeight) return;
      app.renderer.resize(el.clientWidth, el.clientHeight);
      if (live.current) fit(live.current, el.clientWidth, el.clientHeight);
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
      snapshot(m, model);
      fit(m, app.screen.width, app.screen.height);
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
      if (Math.min(u, v) < 0 || Math.max(u, v) > 1) return;
      if (actor.current) {
        const zone = actor.current.hit(u, v);
        if (zone) actor.current.touch(zone);
      } else {
        const head = v < .4;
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
  const [request, setRequest] = useState<Pick<PreviewProps, "base" | "model" | "models">>();
  const actions = useRef<PreviewActions>(null);
  const thumbnails = useRef<Record<string, string>>({});
  useEffect(() => {
    function receive(event: MessageEvent) {
      if (event.source !== window.parent) return;
      const message = event.data;
      switch (message?.type) {
        case "load": setRequest({ base: message.base, model: message.model, models: message.models }); break;
        case "expression": actions.current?.expression(message.index); break;
        case "motion": actions.current?.motion(message.group); break;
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
