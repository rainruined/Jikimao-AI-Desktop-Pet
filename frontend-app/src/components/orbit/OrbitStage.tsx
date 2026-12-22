import React, { useImperativeHandle, useLayoutEffect, useRef } from "react";
import type { Live2DStageHandle, Live2DStageProps } from "../Live2DStage";
import type { HeadRect } from "../../types/pet";
import { loadModelPosition, saveModelPosition } from "../../services/config";
import { beginWindowDrag, mouseInScene, onViewport, viewport, workArea } from "../../services/petViewport";
import { animateCat, coreHint, orbitThumbnail, type Zone } from "./orbit";
import { t } from "../../i18n";
import "./orbit.css";

const UNIT = 920;
const NAME = "jikimao_orbit";
type Pose = { x: number; y: number; scale: number };
type Props = Live2DStageProps & { fallback?: Live2DStageHandle["fallbackReason"] };

function fit(p: Pose): Pose {
  const { width, height } = workArea();
  const scale = Math.min(.8, width * .57 / UNIT, height * .9 / UNIT,
    Math.max(.1, Number.isFinite(p.scale) ? p.scale : .3));
  const edge = scale * UNIT * .49;
  return { x: Math.max(edge, Math.min(width - edge, p.x)),
    y: Math.max(edge, Math.min(height - edge, p.y)), scale };
}

function start(holder: HTMLDivElement, props: () => Props) {
  const initial = () => {
    const info = props().fallback ? null : props().modelInfo;
    const { width, height } = workArea();
    const shifted = !!(info?.initialXshift || info?.initialYshift);
    return fit({ x: width * (shifted ? .5 : .81) + (info?.initialXshift || 0),
      y: height * (shifted ? .5 : .69) + (info?.initialYshift || 0), scale: info?.kScale || .3 });
  };
  const saved = loadModelPosition(NAME);
  let pos = saved ? fit({ ...saved, scale: saved.scale ?? .3 }) : initial();
  let area = workArea();
  let nativeDrag: ReturnType<typeof beginWindowDrag> = null;
  let drag: { pointer: number; x: number; y: number; start: Pose; moved: boolean; zone: Zone } | null = null;
  const cat = animateCat(holder, () => !!props().thinking, () =>
    !props().fallback && !drag && !props().isBusy() ? props().music : undefined);
  const taps = { head: [] as number[], body: [] as number[] };
  let hovering = false;
  function hover(value: boolean) {
    if (value === hovering) return;
    hovering = value;
    window.petApi?.updateComponentHover("live2d-model", value);
  }
  function head(): HeadRect {
    const size = pos.scale * UNIT;
    return { left: pos.x - .45 * size, right: pos.x + .45 * size,
      top: pos.y - .485 * size, bottom: pos.y - .04 * size };
  }
  function place() {
    const view = viewport(), size = pos.scale * UNIT;
    holder.style.width = holder.style.height = size + "px";
    holder.style.left = (pos.x - size / 2 - (view?.left ?? 0)) + "px";
    holder.style.top = (pos.y - size / 2 - (view?.top ?? 0)) + "px";
  }
  function publish(commit: boolean) {
    place();
    const size = pos.scale * UNIT / 2;
    window.petApi?.updateModelRect?.({ left: Math.floor(pos.x - size), top: Math.floor(pos.y - size),
      right: Math.ceil(pos.x + size), bottom: Math.ceil(pos.y + size) }, true);
    props().onHeadRectChange?.(head());
    if (!props().fallback) {
      if (!drag) props().onTransformChange?.(pos.scale, pos.x - area.width / 2, pos.y - area.height / 2);
      if (commit) saveModelPosition(NAME, pos);
    }
  }
  function resize() {
    const next = workArea();
    if (nativeDrag) return;
    if (area.width === next.width && area.height === next.height) return place();
    area = next;
    pos = fit(pos);
    publish(false);
  }
  function aim(cx: number, cy: number) {
    const size = pos.scale * UNIT, view = viewport();
    cat.gaze((cx + (view?.left ?? 0) - pos.x + size * .025) / Math.max(85, size * .54),
      (cy + (view?.top ?? 0) - pos.y + size * .14) / Math.max(85, size * .42));
  }
  const offGaze = window.petApi?.onGaze?.(e => { if (e.active && !drag) aim(e.x, e.y); });
  const hit = (e: MouseEvent) => cat.zoneAt(e.clientX, e.clientY);

  function down(e: PointerEvent) {
    if (drag || e.button !== 0 || !e.isPrimary) return;
    const zone = hit(e);
    if (!zone) return;
    const point = mouseInScene(e);
    drag = { pointer: e.pointerId, ...point, start: pos, moved: false, zone };
    try { holder.setPointerCapture(e.pointerId); } catch { /* A forwarded or synthetic mouse. */ }
    hover(true);
    window.petApi?.updateComponentHover("live2d-drag", true);
  }
  function move(e: PointerEvent) {
    if (!drag || e.pointerId !== drag.pointer) return;
    if (e.pointerType === "mouse" && !(e.buttons & 1)) return finish();
    const point = mouseInScene(e);
    const dx = point.x - drag.x, dy = point.y - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) <= 3) return;
    if (!drag.moved) nativeDrag = beginWindowDrag();
    drag.moved = true;
    const prev = pos.x;
    pos = { ...pos, x: drag.start.x + dx, y: drag.start.y + dy };
    cat.drag(true, pos.x - prev);
    if (nativeDrag) nativeDrag.move(dx, dy);
    else {
      pos = fit(pos);
      publish(false);
    }
  }
  function finish(e?: PointerEvent) {
    if (!drag || (e && e.pointerId !== drag.pointer)) return;
    const { pointer, moved, zone, start } = drag;
    if (nativeDrag) {
      if (e) {
        const point = mouseInScene(e);
        nativeDrag.move(point.x - drag.x, point.y - drag.y);
      }
      const drop = nativeDrag.drop();
      nativeDrag = null;
      area = workArea();
      pos = drop ? fit({ ...start, x: start.x + drop.dx, y: start.y + drop.dy }) : start;
    }
    drag = null;
    if (holder.hasPointerCapture(pointer)) holder.releasePointerCapture(pointer);
    cat.drag(false);
    window.petApi?.updateComponentHover("live2d-drag", false);
    hover(!!e && !!hit(e));
    if (moved) publish(true);
    else if (e) {
      cat.touch(zone);
      if (zone === "tail") return;
      const times = taps[zone], now = performance.now();
      times.push(now);
      while (now - times[0] > 6000) times.shift();
      props().onTapPart(zone, times.length);
    }
  }
  const cancel = () => { finish(); hover(false); };
  const leave = () => { if (!drag) hover(false); };
  // Windows forwards mousemove but does not reliably forward pointermove
  // through a transparent, click-through BrowserWindow.
  function track(e: MouseEvent) {
    if (drag) return;
    const over = !!hit(e);
    hover(over);
    if (over) aim(e.clientX, e.clientY);
  }
  function wheel(e: WheelEvent) {
    if (drag || !hit(e) || !e.deltaY) return;
    e.preventDefault();
    pos = fit({ ...pos, scale: pos.scale * (e.deltaY < 0 ? 1.06 : 1 / 1.06) });
    publish(true);
  }
  function menu(e: MouseEvent) {
    if (!hit(e)) return;
    e.preventDefault();
    props().onContextMenu?.();
  }
  const offViewport = onViewport(resize);
  const controller = new AbortController();
  const { signal } = controller;
  window.addEventListener("resize", resize, { signal });
  window.addEventListener("pointerdown", down, { signal });
  window.addEventListener("pointermove", move, { signal });
  window.addEventListener("pointerup", finish, { signal });
  holder.addEventListener("lostpointercapture", () => { if (drag) cancel(); }, { signal });
  window.addEventListener("pointercancel", cancel, { signal });
  window.addEventListener("blur", cancel, { signal });
  window.addEventListener("mousemove", track, { signal });
  document.addEventListener("mouseleave", leave, { signal });
  window.addEventListener("wheel", wheel, { passive: false, signal });
  window.addEventListener("contextmenu", menu, { signal });
  publish(false);
  props().onModelLoaded?.(true);
  const api: Live2DStageHandle = {
    portrait: () => orbitThumbnail,
    figure: () => ({ src: orbitThumbnail, canvas: { width: UNIT, height: UNIT }, crop: { x: 0, y: 0, width: 1, height: 1 } }),
    fallbackReason: props().fallback,
    setExpression: cat.expression, speak: cat.speak, quiet: cat.quiet,
    setLipSync: cat.lip, playMotion: cat.motion, getHeadRect: head,
    isDragging: () => !!drag,
    applyLiveTransform(scale, x, y) {
      pos = fit({ scale, x: area.width / 2 + x, y: area.height / 2 + y });
      publish(true);
    },
    resetPosition() { pos = initial(); publish(true); },
  };
  return { api, dispose() {
    controller.abort();
    nativeDrag?.cancel();
    offGaze?.();
    offViewport();
    cat.dispose();
    hover(false);
    window.petApi?.updateComponentHover("live2d-drag", false);
    window.petApi?.updateModelRect?.(null);
    props().onHeadRectChange?.(null);
    props().onModelLoaded?.(false);
  } };
}

export const OrbitStage = React.forwardRef<Live2DStageHandle, Props>(function OrbitStage(props, ref) {
  const holder = useRef<HTMLDivElement>(null);
  const actor = useRef<ReturnType<typeof start> | null>(null);
  const latest = useRef(props);
  latest.current = props;
  useLayoutEffect(() => {
    actor.current = start(holder.current!, () => latest.current);
    return () => { actor.current?.dispose(); actor.current = null; };
  }, [props.modelInfo?.name, props.fallback]);
  useImperativeHandle(ref, () => actor.current!.api, [props.modelInfo?.name, props.fallback]);
  return <div className="live2d-stage">
    <div className="orbit-pet" ref={holder}>
      <canvas className="orbit-art" width={640} height={640} aria-label={t("桌宠立绘")}/>
    </div>
    {props.fallback && <div className="orbit-missing" role="status">
      {props.fallback === "model" ? t("立绘加载失败，暂用轻量立绘。请从托盘打开控制台，在「角色工坊」换一套立绘或重新导入。") : t(coreHint)}
    </div>}
  </div>;
});
