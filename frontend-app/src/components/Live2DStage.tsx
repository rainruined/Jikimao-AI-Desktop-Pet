import React, { useEffect, useImperativeHandle, useRef } from "react";
import { t } from "../i18n";
import { adaptCubism, attachDragPose, attachStarCat } from "../services/starCat";
import { attachGrokLipSync } from "../services/grokLipSync";
import type { MusicCue } from "../services/musicDance";
import { beginWindowDrag, homePosition, keepReachable, mouseInScene, onViewport, viewport, workArea } from "../services/petViewport";
import * as PIXI from "pixi.js";
import { Live2DModel } from "pixi-live2d-display-lipsyncpatch/cubism4";
import type { HeadRect, Live2DModelInfo } from "../types/pet";
import { loadModelPosition, resolveBackendUrl, saveModelPosition } from "../services/config";
import { modelFigure, modelPortrait, type Figure } from "../services/modelPortrait";
import { canvasCrop, frameTransform, getFraming, insideFrame, subscribeFraming, visibleFraction } from "../services/framing";

// pixi-live2d-display registers itself against global PIXI.Ticker
(window as unknown as { PIXI: typeof PIXI }).PIXI = PIXI;

export interface Live2DStageHandle {
  portrait?: () => string | undefined;
  figure?: () => Figure | undefined;
  fallbackReason?: "core" | "model";
  setExpression: (indexOrName: number | string, preview?: boolean) => void;
  speak: (value: number | string | undefined, text: string, voiced: boolean, tap: boolean) => void;
  quiet: () => void;
  playMotion: (group: string) => void;
  setLipSync: (value: number) => void;
  getHeadRect: () => HeadRect | null;
  applyLiveTransform: (scale: number, xShift: number, yShift: number) => void;
  resetPosition: () => void;
  isDragging: () => boolean;
}

export interface Live2DStageProps {
  backendHttpUrl?: string;
  modelInfo: Live2DModelInfo | null;
  isBusy: () => boolean;
  thinking?: boolean;
  music?: MusicCue;
  onTapPart: (part: "head" | "body", count: number) => void;
  onContextMenu?: () => void;
  onModelLoaded?: (loaded: boolean) => void;
  onModelError?: () => void;
  onHeadRectChange?: (rect: HeadRect | null) => void;
  onTransformChange?: (scale: number, xShift: number, yShift: number) => void;
}

export const Live2DStage = React.forwardRef<Live2DStageHandle, Live2DStageProps>(
  function Live2DStage(
    {
      backendHttpUrl,
      modelInfo,
      isBusy,
      thinking = false,
      music,
      onTapPart,
      onContextMenu,
      onModelLoaded,
      onModelError,
      onHeadRectChange,
      onTransformChange,
    },
    ref
  ) {
    const hostRef = useRef<HTMLDivElement | null>(null);
    const appRef = useRef<PIXI.Application | null>(null);
    const modelRef = useRef<Live2DModel | null>(null);
    const loadedRef = useRef<Live2DModelInfo | null>(null);
    const fractionRef = useRef(1);
    const scaleRef = useRef(1);
    const starRef = useRef<ReturnType<typeof attachStarCat> | null>(null);
    const grokVoiceRef = useRef<ReturnType<typeof attachGrokLipSync>>(null);
    const lipValueRef = useRef(0);
    const hoveringRef = useRef(false);
    const draggingRef = useRef(false);
    const dragPoseRef = useRef<((active: boolean) => void) | null>(null);
    const dragStartRef = useRef({ x: 0, y: 0 });
    const dragOffsetRef = useRef({ dx: 0, dy: 0 });
    const dragMovedRef = useRef(false);
    const windowDragRef = useRef<ReturnType<typeof beginWindowDrag>>(null);
    const lastCursorRef = useRef({ x: -9999, y: -9999 });
    const gazeRelaxTimerRef = useRef<number | null>(null);
    const tapLockUntilRef = useRef(0);
    const tapTimesRef = useRef<{ head: number[]; body: number[] }>({ head: [], body: [] });
    const hoppingRef = useRef(false);
    const modelInfoRef = useRef<Live2DModelInfo | null>(modelInfo);
    const isBusyRef = useRef(isBusy);
    const musicRef = useRef(music);
    musicRef.current = music;
    const thinkingRef = useRef(thinking);
    thinkingRef.current = thinking;
    const onTapPartRef = useRef(onTapPart);
    const onContextMenuRef = useRef(onContextMenu);
    const onModelLoadedRef = useRef(onModelLoaded);
    const onModelErrorRef = useRef(onModelError);

    modelInfoRef.current = modelInfo;
    isBusyRef.current = isBusy;
    onTapPartRef.current = onTapPart;
    onContextMenuRef.current = onContextMenu;
    onModelLoadedRef.current = onModelLoaded;
    onModelErrorRef.current = onModelError;

    const sizeModel = (m: Live2DModel, scale: number) => {
      const fraction = fractionRef.current;
      const area = workArea();
      const { width, height } = m.internalModel;
      // An imported rig can have a canvas thousands of pixels across. Even at
      // maximum zoom leave room for subtitles and keep the rest of the player free.
      if (viewport()) scale = Math.min(scale, area.width * .57 * fraction / Math.max(1, width),
        area.height * .94 / Math.max(1, height));
      const frame = frameTransform(scale, fraction);
      scaleRef.current = scale;
      m.anchor.set(.5, frame.anchorY);
      m.scale.set(frame.scale);
      return scale;
    };

    const syncCrop = (m: Live2DModel) => {
      const app = appRef.current;
      if (!app) return;
      const bottom = app.stage.y + m.y + m.internalModel.height * m.scale.y * m.anchor.y;
      (app.view as HTMLCanvasElement).style.clipPath = canvasCrop(fractionRef.current, bottom);
    };

    const desktopBox = (m: Live2DModel) => {
      const b = m.getBounds();
      const stage = appRef.current?.stage;
      return { x: b.x - (stage?.x ?? 0), y: b.y - (stage?.y ?? 0), width: b.width, height: b.height };
    };

    const syncModelRect = () => {
      const m = modelRef.current;
      if (m) syncCrop(m);
      if (!m || (starRef.current && !viewport())) {
        // The native fallback only knows rectangles. Let the moving meshes
        // decide hover for StarCat via Electron's forwarded mouse events.
        window.petApi?.updateModelRect?.(null);
        return;
      }
      try {
        const b = desktopBox(m);
        if (b && b.width > 10 && b.height > 10) {
          window.petApi?.updateModelRect?.({
            left: Math.round(b.x),
            top: Math.round(b.y),
            right: Math.round(b.x + b.width),
            bottom: Math.round(b.y + b.height * fractionRef.current),
          }, Boolean(starRef.current));
        }
      } catch {
        // ignore
      }
    };

    const computeHeadRect = (): HeadRect | null => {
      const m = modelRef.current;
      if (!m) return null;
      try {
        const b = desktopBox(m);
        if (!b || b.width <= 0 || b.height <= 0) return null;
        // The normal form has two interactive stars just outside the ears.
        // Include both in the clear space reserved around the face.
        const inset = starRef.current ? .055 : .18;
        return {
          left: b.x + b.width * inset,
          right: b.x + b.width * (1 - inset),
          top: b.y,
          bottom: b.y + b.height * (starRef.current ? .23 : modelInfoRef.current?.name === "GrokChan" ? .27 : .34),
        };
      } catch {
        return null;
      }
    };

    const setHoverState = (hover: boolean) => {
      if (hoveringRef.current === hover) return;
      hoveringRef.current = hover;
      window.petApi?.updateComponentHover("live2d-model", hover);
    };

    const doHop = () => {
      const m = modelRef.current;
      if (!m || hoppingRef.current) return;
      hoppingRef.current = true;
      const baseY = m.y;
      const duration = 400;
      const heightPx = Math.max(24, Math.min(54, m.height * fractionRef.current * 0.08));
      let t0 = 0;
      let lastOff = 0;
      const step = (ts: number) => {
        if (!t0) t0 = ts;
        const k = Math.min(1, (ts - t0) / duration);
        const off = k < 1 ? -heightPx * Math.sin(Math.PI * k) * (1 - 0.35 * k) : 0;
        if (modelRef.current === m) {
          m.y = m.y - lastOff + off;
          syncCrop(m);
        }
        lastOff = off;
        if (k < 1 && modelRef.current === m) {
          requestAnimationFrame(step);
        } else {
          if (modelRef.current === m && !draggingRef.current) {
            m.y = baseY;
            syncCrop(m);
          }
          hoppingRef.current = false;
        }
      };
      requestAnimationFrame(step);
    };

    // A new role can render before the old outfit's effect has cleaned up.
    const isCurrent = () => {
      const loaded = loadedRef.current;
      return !!loaded && loaded.name === modelInfoRef.current?.name && loaded.url === modelInfoRef.current.url;
    };
    useImperativeHandle(ref, () => ({
      portrait: () => isCurrent() ? modelPortrait(appRef.current, modelRef.current) : undefined,
      figure: () => isCurrent() ? modelFigure(appRef.current, modelRef.current) : undefined,
      speak: (value, text, voiced, tap) => {
        grokVoiceRef.current?.(voiced);
        if (starRef.current) starRef.current.line(value, text, voiced, tap);
        else if (value !== undefined) void modelRef.current?.expression(value).catch(() => {});
      },
      quiet: () => {
        lipValueRef.current = 0;
        grokVoiceRef.current?.(false);
        starRef.current?.quiet();
      },
      setExpression: (indexOrName, preview) => {
        if (starRef.current) return starRef.current.expression(indexOrName, preview);
        const m = modelRef.current;
        if (!m) return;
        try {
          void m.expression(indexOrName);
        } catch {
          // ignore
        }
      },
      playMotion: (group: string) => {
        if (starRef.current) return starRef.current.preview(group);
        const m = modelRef.current;
        if (!m) return;
        try {
          if (group === "Phone" && modelInfoRef.current?.name === "GrokChan") {
            void m.motion("Phone", 0, 2, { resetExpression: false }).catch(() => {});
          } else {
            void m.motion(group).catch(() => {});
          }
        } catch {
          // ignore
        }
      },
      setLipSync: (value: number) => {
        lipValueRef.current = Math.max(0, Math.min(1, value));
        starRef.current?.lip(lipValueRef.current);
      },
      getHeadRect: computeHeadRect,
      applyLiveTransform: (scale: number, xShift: number, yShift: number) => {
        const m = modelRef.current;
        if (!m) return;
        const requestedScale = scale;
        scale = sizeModel(m, scale);
        const pos = keepReachable(workArea().width * 0.5 + xShift, workArea().height * 0.5 + yShift);
        m.position.set(pos.x, pos.y);
        if (requestedScale !== scale) onTransformChange?.(scale, m.x - workArea().width * .5, m.y - workArea().height * .5);
        if (modelInfoRef.current?.name) {
          saveModelPosition(modelInfoRef.current.name, { x: m.x, y: m.y, scale });
        }
        onHeadRectChange?.(computeHeadRect());
        syncModelRect();
      },
      resetPosition: () => {
        const m = modelRef.current;
        const info = modelInfoRef.current;
        if (!m || !info) return;
        // A default the owner saved is used as it is. Stock sizes still fit the screen.
        const scale = sizeModel(m, (starRef.current || info.imported) && !info.initialXshift && !info.initialYshift ?
          Math.min(info.kScale, workArea().height * .58 / m.internalModel.height) : info.kScale || 0.23);
        const home = homePosition(info);
        m.position.set(home.x, home.y);
        saveModelPosition(info.name, { x: m.x, y: m.y, scale });
        onHeadRectChange?.(computeHeadRect());
        syncModelRect();
        onTransformChange?.(scale, m.x - workArea().width * 0.5, m.y - workArea().height * 0.5);
      },
      isDragging: () => draggingRef.current,
    }));

    // Release the old bounds before a replacement (including the lightweight
    // fallback) publishes its own bounds in its layout effect.
    React.useLayoutEffect(() => () => {
      window.petApi?.updateModelRect?.(null);
    }, []);

    // Initialize PIXI Application once
    useEffect(() => {
      const host = hostRef.current;
      if (!host) return;

      let app: PIXI.Application;
      try {
        app = new PIXI.Application({
          width: viewport()?.width ?? window.innerWidth,
          height: viewport()?.height ?? window.innerHeight,
          backgroundAlpha: 0,
          antialias: true,
          // Retain the last completed transparent frame across compositor
          // repaints, including when the pet is visible but has no focus.
          preserveDrawingBuffer: Boolean(viewport()),
          autoDensity: true,
          resolution: window.devicePixelRatio || 1,
        });
      } catch {
        onModelErrorRef.current?.();
        return;
      }
      if (viewport()) app.ticker.maxFPS = 60;
      appRef.current = app;
      const alignScene = () => {
        const view = viewport();
        app.stage.position.set(-(view?.left ?? 0), -(view?.top ?? 0));
      };
      alignScene();
      host.innerHTML = "";
      host.appendChild(app.view as HTMLCanvasElement);

      // Drive lip sync cleanly every frame
      app.ticker.add(() => {
        const m = modelRef.current;
        if (!m) return;
        if (starRef.current) {
          starRef.current.activity(thinkingRef.current, isBusyRef.current(), draggingRef.current, musicRef.current);
          return;
        }
        if (grokVoiceRef.current) return;
        const core = (m.internalModel as unknown as { coreModel?: { setParameterValueById?: (id: string, val: number) => void } })?.coreModel;
        if (core?.setParameterValueById) {
          core.setParameterValueById("ParamMouthOpenY", lipValueRef.current);
        }
      });

      let area = workArea();
      // Pixi rounds backing pixels and divides by resolution again. At
      // 125% its screen.height can be 619.2 for a requested 619 DIP frame.
      let requestedWidth = viewport()?.width ?? window.innerWidth;
      let requestedHeight = viewport()?.height ?? window.innerHeight;
      const onResize = () => {
        // Native IPC can precede Chromium's resize event by a frame (or longer
        // on a hidden/throttled desktop). Resize and move the scene together.
        const bounds = viewport();
        const width = bounds?.width ?? window.innerWidth;
        const height = bounds?.height ?? window.innerHeight;
        const dpi = window.devicePixelRatio || 1;
        const scaleChanged = app.renderer.resolution !== dpi;
        if (scaleChanged) app.renderer.resolution = dpi;
        const resized = scaleChanged || requestedWidth !== width || requestedHeight !== height;
        alignScene();
        if (modelRef.current) syncCrop(modelRef.current);
        if (resized) {
          requestedWidth = width;
          requestedHeight = height;
          app.renderer.resize(width, height);
          // Resizing a WebGL canvas clears it synchronously. Paint in the same
          // task so the compositor never has to wait for the next ticker.
          if (modelRef.current) app.render();
        }
        const next = workArea();
        if (next.width === area.width && next.height === area.height && viewport()) return;
        area = next;
        const m = modelRef.current;
        if (m && viewport()) {
          sizeModel(m, scaleRef.current);
          const pos = keepReachable(m.x, m.y);
          m.position.set(pos.x, pos.y);
        }
        onHeadRectChange?.(computeHeadRect());
        syncModelRect();
      };
      const offViewport = onViewport(onResize);
      window.addEventListener("resize", onResize);

      // Hit-test cursor against Live2D bounding box so empty transparent pixels pass straight through!
      // Using mousemove/mousedown/mouseup (NOT pointer*) because Electron's Windows forward:true
      // reliably forwards WM_MOUSEMOVE even right after startup before the window is ever focused.
      const isPointOnModel = (clientX: number, clientY: number): boolean => {
        const m = modelRef.current;
        if (!m) return false;
        const b = m.getBounds();
        const u = (clientX - b.x) / b.width, v = (clientY - b.y) / b.height;
        return insideFrame(u, v, fractionRef.current) && (!starRef.current || !!starRef.current.hit(u, v));
      };

      const finishDrag = (clientX: number, clientY: number, cancelled = false) => {
        if (!draggingRef.current) return;
        draggingRef.current = false;
        dragPoseRef.current?.(false);
        const drop = windowDragRef.current?.drop();
        windowDragRef.current = null;
        window.petApi?.updateComponentHover("live2d-drag", false);
        const m = modelRef.current;
        if (!m) return;

        if (dragMovedRef.current || cancelled) {
          if (dragMovedRef.current) {
            if (drop) {
              const start = dragStartRef.current, offset = dragOffsetRef.current;
              const pos = keepReachable(start.x + offset.dx + drop.dx, start.y + offset.dy + drop.dy);
              m.position.set(pos.x, pos.y);
              onResize();
              // A drop can put the caption on the other side of the pet.
              // Paint the new crop before Chromium presents the next frame.
              app.render();
            }
            if (modelInfoRef.current?.name) {
              saveModelPosition(modelInfoRef.current.name, { x: m.x, y: m.y, scale: scaleRef.current });
            }
            onTransformChange?.(scaleRef.current, m.x - workArea().width * 0.5, m.y - workArea().height * 0.5);
            onHeadRectChange?.(computeHeadRect());
            syncModelRect();
          }
          setHoverState(isPointOnModel(clientX, clientY));
          return;
        }

        // Click (not drag) -> Head / Body tap interaction!
        const b = m.getBounds();
        const relY = b.height > 0 ? (clientY - b.y) / b.height : 0.5;
        if (!insideFrame((clientX - b.x) / b.width, relY, fractionRef.current)) return;
        if (starRef.current) {
          const zone = starRef.current.hit((clientX - b.x) / b.width, relY);
          if (!zone) return;
          const count = starRef.current.touch(zone);
          // The existing spoken tap lines refer to hair or body specifically.
          if (count && (zone === "head" || zone === "body")) onTapPartRef.current(zone, count);
          return;
        }
        const part = relY <= (modelInfoRef.current?.name === "GrokChan" ? .27 : .42) ? "head" : "body";
        const now = Date.now();
        const ts = tapTimesRef.current[part];
        ts.push(now);
        while (ts.length && now - ts[0] > 6000) ts.shift();

        if (now >= tapLockUntilRef.current) {
          tapLockUntilRef.current = now + (part === "head" ? 2400 : 1500);
          try {
            const info = modelInfoRef.current;
            const group = info?.touch ? info.touch[part] : part === "head" ? "TapHead" : "TapBody";
            if (group) void m.motion(group).catch(() => {});
          } catch {
            // ignore
          }
          if (!isBusyRef.current()) {
            const em = modelInfoRef.current?.emotionMap;
            const exprIdx = (part === "head" ? em?.joy : em?.surprise) ??
              (modelInfoRef.current?.imported ? undefined : part === "head" ? 4 : 3);
            try {
              if (exprIdx !== undefined) void m.expression(exprIdx).catch(() => {});
            } catch {
              // ignore
            }
          }
          if (part === "body") doHop();
        }
        onTapPartRef.current(part, ts.length);
      };

      const onMouseMove = (e: MouseEvent) => {
        lastCursorRef.current = { x: e.clientX, y: e.clientY };
        const m = modelRef.current;
        if (draggingRef.current && m) {
          if ((e.buttons & 1) === 0) {
            finishDrag(e.clientX, e.clientY, true);
            return;
          }
          const cursor = mouseInScene(e);
          const dist = Math.hypot(cursor.x - dragStartRef.current.x, cursor.y - dragStartRef.current.y);
          if (dist > 3 && !dragMovedRef.current) {
            dragMovedRef.current = true;
            windowDragRef.current = beginWindowDrag();
            dragPoseRef.current?.(true);
          }
          if (windowDragRef.current) {
            windowDragRef.current.move(cursor.x - dragStartRef.current.x, cursor.y - dragStartRef.current.y);
          } else if (dragMovedRef.current) {
            const pos = keepReachable(cursor.x + dragOffsetRef.current.dx, cursor.y + dragOffsetRef.current.dy);
            m.position.set(pos.x, pos.y);
            syncCrop(m);
            onHeadRectChange?.(computeHeadRect());
            if (viewport()) syncModelRect();
          }
          return;
        }
        setHoverState(isPointOnModel(e.clientX, e.clientY));
      };

      const onControl = (target: EventTarget | null) => target instanceof Element &&
        !!target.closest(".studio-shade, .glass-panel, .floating-pill, .quick-input-bar, .comic-bubble, .lightbox-backdrop, .overlay-click-catch, .agy-opening");
      const onMouseDown = (e: MouseEvent) => {
        if (e.button !== 0 || onControl(e.target)) return;
        const m = modelRef.current;
        if (!m || !isPointOnModel(e.clientX, e.clientY)) return;
        draggingRef.current = true;
        dragMovedRef.current = false;
        const cursor = mouseInScene(e);
        dragStartRef.current = cursor;
        dragOffsetRef.current = { dx: m.x - cursor.x, dy: m.y - cursor.y };
        setHoverState(true);
        window.petApi?.updateComponentHover("live2d-drag", true);
      };

      const onMouseUp = (e: MouseEvent) => {
        if (windowDragRef.current) {
          const cursor = mouseInScene(e);
          windowDragRef.current.move(cursor.x - dragStartRef.current.x, cursor.y - dragStartRef.current.y);
        }
        finishDrag(e.clientX, e.clientY, false);
      };

      let captured: number | null = null;
      const captureMouse = (event: PointerEvent) => {
        if (!viewport() || event.button !== 0 || event.pointerType !== "mouse" || onControl(event.target) ||
            !isPointOnModel(event.clientX, event.clientY)) return;
        try {
          // Keep mouseup delivery if the moving native frame lags behind a fast drag.
          host.setPointerCapture(event.pointerId);
          captured = event.pointerId;
        } catch { /* No capture support on synthetic or forwarded events. */ }
      };
      const endLostDrag = () => {
        if (draggingRef.current) finishDrag(lastCursorRef.current.x, lastCursorRef.current.y, true);
        setHoverState(false);
      };
      let cancelDragTimer: number | undefined;
      const onCaptureLost = (event: PointerEvent) => {
        if (event.pointerId !== captured) return;
        captured = null;
        // Do not turn an ordinary pointerup followed by mouseup into a cancelled tap.
        if (draggingRef.current) {
          window.clearTimeout(cancelDragTimer);
          cancelDragTimer = window.setTimeout(() => {
            if (captured === null && draggingRef.current) endLostDrag();
          }, 0);
        }
      };
      const onWindowBlur = (event: Event) => {
        if (event instanceof MouseEvent && draggingRef.current && (event.buttons & 1)
            && captured !== null && host.hasPointerCapture(captured)) return;
        endLostDrag();
      };

      const onWheel = (e: WheelEvent) => {
        if (draggingRef.current) return;
        if ((e.target as HTMLElement | null)?.closest(".comic-scroll, .agy-opening, .studio-shade, .glass-panel")) return;
        const m = modelRef.current;
        if (!m || !isPointOnModel(e.clientX, e.clientY)) return;
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.06 : 0.94;
        const scale = scaleRef.current;
        const nextScale = sizeModel(m, Math.max(Math.min(.08, scale), Math.min(1.5, scale * factor)));
        if (modelInfoRef.current?.name) {
          saveModelPosition(modelInfoRef.current.name, { x: m.x, y: m.y, scale: nextScale });
        }
        onTransformChange?.(nextScale, m.x - workArea().width * 0.5, m.y - workArea().height * 0.5);
        onHeadRectChange?.(computeHeadRect());
        syncModelRect();
      };

      const onContextMenuEvent = (e: MouseEvent) => {
        const target = e.target as HTMLElement | null;
        if (target && target.closest(".studio-shade, .glass-panel, .floating-pill, .quick-input-bar, .lightbox-backdrop")) {
          return;
        }
        if (isPointOnModel(e.clientX, e.clientY)) {
          e.preventDefault();
          onContextMenuRef.current?.();
        }
      };

      const offGaze = window.petApi?.onGaze?.((ev) => {
        const m = modelRef.current;
        if (!m || draggingRef.current) return;
        const fc = (
          m.internalModel as unknown as {
            focusController?: { focus: (x: number, y: number, instant?: boolean) => void };
          }
        )?.focusController;
        if (!fc || typeof fc.focus !== "function") return;

        if (gazeRelaxTimerRef.current !== null) {
          window.clearTimeout(gazeRelaxTimerRef.current);
          gazeRelaxTimerRef.current = null;
        }

        if (ev.active) {
          const b = m.getBounds();
          const eyeX = b && b.width > 0 ? b.x + b.width * 0.5 : m.x;
          const eyeY = b && b.height > 0 ? b.y + b.height *
            (starRef.current ? .17 : modelInfoRef.current?.name === "GrokChan" ? .21 : .24) : m.y - 80;
          const spanX = Math.max(260, workArea().width * 0.26);
          const spanY = Math.max(200, workArea().height * 0.26);
          const nx = Math.tanh((ev.x - eyeX) / spanX);
          const ny = -Math.tanh((ev.y - eyeY) / spanY);
          fc.focus(nx, ny);
        } else {
          // Keep glancing briefly at the spot you just clicked, then gently return gaze forward
          gazeRelaxTimerRef.current = window.setTimeout(() => {
            gazeRelaxTimerRef.current = null;
            const cur = modelRef.current;
            const curFc = (
              cur?.internalModel as unknown as {
                focusController?: { focus: (x: number, y: number, instant?: boolean) => void };
              }
            )?.focusController;
            curFc?.focus(0, 0);
          }, 1800);
        }
      });

      window.addEventListener("mousemove", onMouseMove);
      // The transparent stage ignores pointer hits. Capture via the window
      // so a fast drag can leave the moving client area without losing mouseup.
      window.addEventListener("pointerdown", captureMouse, true);
      host.addEventListener("lostpointercapture", onCaptureLost);
      window.addEventListener("pointercancel", endLostDrag);
      window.addEventListener("mousedown", onMouseDown);
      window.addEventListener("mouseup", onMouseUp);
      window.addEventListener("contextmenu", onContextMenuEvent);
      window.addEventListener("blur", onWindowBlur);
      document.addEventListener("mouseleave", onWindowBlur);
      window.addEventListener("wheel", onWheel, { passive: false });

      return () => {
        offGaze?.();
        offViewport();
        if (gazeRelaxTimerRef.current !== null) {
          window.clearTimeout(gazeRelaxTimerRef.current);
          gazeRelaxTimerRef.current = null;
        }
        window.removeEventListener("resize", onResize);
        window.removeEventListener("mousemove", onMouseMove);
        window.clearTimeout(cancelDragTimer);
        window.removeEventListener("pointerdown", captureMouse, true);
        host.removeEventListener("lostpointercapture", onCaptureLost);
        window.removeEventListener("pointercancel", endLostDrag);
        window.removeEventListener("mousedown", onMouseDown);
        window.removeEventListener("mouseup", onMouseUp);
        window.removeEventListener("contextmenu", onContextMenuEvent);
        window.removeEventListener("blur", onWindowBlur);
        document.removeEventListener("mouseleave", onWindowBlur);
        window.removeEventListener("wheel", onWheel);
        windowDragRef.current?.cancel();
        windowDragRef.current = null;
        window.petApi?.updateComponentHover("live2d-drag", false);
        setHoverState(false);
        app.destroy(true, { children: true });
        appRef.current = null;
        modelRef.current = null;
        loadedRef.current = null;
      };
    }, []);

    // Load or swap Live2D model whenever modelInfo.url changes
    useEffect(() => {
      const app = appRef.current;
      if (!app || !modelInfo?.url) return;
      let cancelled = false;
      const unsubscribe = subscribeFraming(() => {
        const m = modelRef.current;
        const fraction = visibleFraction(modelInfo, getFraming(modelInfo));
        if (!m || fraction === fractionRef.current) return;
        fractionRef.current = fraction;
        const scale = sizeModel(m, scaleRef.current);
        syncModelRect();
        setHoverState(false);
        onTransformChange?.(scale, m.x - workArea().width * .5, m.y - workArea().height * .5);
        onHeadRectChange?.(computeHeadRect());
        app.render();
      });

      const load = async () => {
        loadedRef.current = null;
        if (hostRef.current) delete hostRef.current.dataset.loadedOutfit;
        onModelLoadedRef.current?.(false);
        starRef.current = null;
        grokVoiceRef.current = null;
        dragPoseRef.current = null;
        windowDragRef.current?.cancel();
        windowDragRef.current = null;
        lipValueRef.current = 0;
        tapTimesRef.current = { head: [], body: [] };
        tapLockUntilRef.current = 0;
        draggingRef.current = false;
        window.petApi?.updateComponentHover("live2d-drag", false);
        setHoverState(false);
        window.petApi?.updateModelRect?.(null);
        if (modelRef.current) {
          app.stage.removeChild(modelRef.current);
          modelRef.current.destroy();
          modelRef.current = null;
        }
        let candidate: Live2DModel | undefined;
        try {
          const fullUrl = backendHttpUrl === undefined
            ? modelInfo.url
            : resolveBackendUrl(backendHttpUrl, modelInfo.url);
          // The plugin's constructor subscribes to the shared ticker even if
          // the load later rejects. Subscribe only once the rig is usable.
          const model = await Live2DModel.from(fullUrl, {
            autoInteract: false, autoUpdate: false, idleMotionGroup: modelInfo.idleMotionGroupName || "Idle",
          });
          if (cancelled) {
            try { adaptCubism(model); } finally { model.destroy(); }
            return;
          }
          candidate = model;
          const core = adaptCubism(model);
          if (modelInfo.reactionProfile === "starcat" && modelInfo.expressionOverrides?.length === 14) {
            starRef.current = attachStarCat(model, core, modelInfo);
            dragPoseRef.current = starRef.current.drag;
          } else if (modelInfo.name === "jikimao" && !modelInfo.imported) {
            dragPoseRef.current = attachDragPose(model, core, true);
          } else if (modelInfo.name === "GrokChan") {
            grokVoiceRef.current = attachGrokLipSync(model, core, () => lipValueRef.current);
          }
          fractionRef.current = visibleFraction(modelInfo, getFraming(modelInfo));
          const saved = loadModelPosition(modelInfo.name);
          const fit = modelInfo.imported ? Math.min(workArea().height * .56 / model.internalModel.height,
            workArea().width * .34 / model.internalModel.width) :
            starRef.current ? workArea().height * .56 / model.internalModel.height : Infinity;
          const scale = sizeModel(model, saved?.scale ?? Math.min(modelInfo.kScale ?? 0.23, fit));
          if (
            saved &&
            saved.x > 40 &&
            saved.x < workArea().width - 40 &&
            saved.y > 40 &&
            saved.y < workArea().height - 40
          ) {
            model.x = saved.x;
            model.y = saved.y;
          } else {
            const home = homePosition(modelInfo);
            model.position.set(home.x, home.y);
          }
          const pos = keepReachable(model.x, model.y);
          model.position.set(pos.x, pos.y);
          app.stage.addChild(model);
          model.updateTransform();
          model.automator.autoUpdate = true;
          modelRef.current = model;
          candidate = undefined;
          syncModelRect();
          loadedRef.current = modelInfo;
          if (hostRef.current) hostRef.current.dataset.loadedOutfit = modelInfo.name;
          onModelLoadedRef.current?.(true);
          onTransformChange?.(scale, model.x - workArea().width * 0.5, model.y - workArea().height * 0.5);
          window.setTimeout(() => {
            if (modelRef.current === model) {
              model.updateTransform();
              onHeadRectChange?.(computeHeadRect());
              syncModelRect();
              const b = model.getBounds();
              const { x, y } = lastCursorRef.current;
              if (insideFrame((x - b.x) / b.width, (y - b.y) / b.height, fractionRef.current) &&
                  (!starRef.current || starRef.current.hit((x - b.x) / b.width, (y - b.y) / b.height))) {
                setHoverState(true);
              }
            }
          }, 120);
        } catch {
          if (candidate) {
            candidate.parent?.removeChild(candidate);
            try { candidate.destroy(); } catch { /* Unsupported rig. */ }
          }
          if (cancelled || modelInfoRef.current?.url !== modelInfo.url || modelInfoRef.current.name !== modelInfo.name) return;
          onModelErrorRef.current?.();
        }
      };

      void load();
      return () => {
        cancelled = true;
        unsubscribe();
      };
    }, [backendHttpUrl, modelInfo?.url, modelInfo?.name]);

    return <div ref={hostRef} className="live2d-stage" role="img" aria-label={t("桌宠立绘")} />;
  }
);
