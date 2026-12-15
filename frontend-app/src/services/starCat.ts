import type { Live2DModel } from "pixi-live2d-display-lipsyncpatch";
import type { Live2DModelInfo } from "../types/pet";
import type { MusicCue } from "./musicDance";

// Only the original full-size rig has the authored 6.6 s pointing dance.
// An imported model may reuse a group name with a totally different meaning.
export function supportsStarBeat(info?: Live2DModelInfo | null) {
  return info?.name === "StarCat_Reactions" && !info.imported && info.reactionProfile === "starcat" &&
    info.expressionOverrides?.length === 14 && info.motionGroups?.includes("StarBeat") === true;
}

export const starFaces = [
  "自然", "微笑", "露齿笑", "惊讶", "眯眼笑", "困倦", "星星眼",
  "含泪", "难过", "呆住", "鼓腮", "右眼眨眼", "左眼眨眼", "戳脸定格",
];
export const starMotions: Record<string, string> = {
  TapHead: "摸头爱心", Reach: "抬手戳脸", ReachWink: "戳脸眨眼", Wave: "挥手",
  TapBody: "受惊护裙", Jealous: "握拳鼓腮",
  Think: "托腮思考", SmoothSkirt: "整理裙摆", Stretch: "伸懒腰", StarBeat: "星光律动", Pastime: "闲时小动作",
  Transitions: "组合动作", Showcase: "表情展示", Idle: "回到待机",
};

interface CubismRuntime {
  drawables: {
    ids: string[];
    renderOrders?: Int32Array;
    opacities: Float32Array;
    vertexPositions: Float32Array[];
    indices: Uint16Array[];
  };
  canvasinfo: { CanvasWidth: number; CanvasHeight: number; PixelsPerUnit: number; CanvasOriginX: number; CanvasOriginY: number };
  getRenderOrders?: () => Int32Array;
  offscreens?: { count: number };
}

interface CubismModel {
  getModel(): CubismRuntime;
  getParameterValueById(id: string): number;
  getDrawableRenderOrders(): Int32Array;
  getDrawableDynamicFlagIsVisible(i: number): boolean;
  getDrawableOpacity(i: number): number;
  setParameterValueById(id: string, value: number, weight?: number): void;
}

// The Pixi adapter uses the pre-5.3 API. Core 6 puts render order on Model.
// Limit the bridge to a single instance and leave legacy Core and Cubism 2 alone.
export function adaptCubism(model: Live2DModel) {
  // The runtime releases the clipping manager unconditionally, even for
  // rigs without masks. Supply the missing disposer only during teardown.
  model.once?.("destroy", () => {
    const engine = model.internalModel as unknown as { renderer?: { _clippingManager?: { release(): void } } };
    if (engine.renderer && !engine.renderer._clippingManager) {
      engine.renderer._clippingManager = { release() {} };
    }
  });
  const core = model.internalModel.coreModel as CubismModel;
  const native = core.getModel?.();
  if (native?.getRenderOrders && !native.drawables.renderOrders) {
    if (native.offscreens?.count) throw new Error("此渲染器暂不支持 Cubism 离屏合成");
    core.getDrawableRenderOrders = native.getRenderOrders.bind(native);
  }
  return core;
}

// A hot skin swap changes the renderer immediately. The open chat socket can
// still send expression indices from its original model until it reconnects.
export function spokenFace(value: string | number | undefined, source?: Live2DModelInfo | null, target?: Live2DModelInfo | null) {
  if (typeof value !== "number" || !source || !target || source.name === target.name) return value;
  const key = Object.keys(source.emotionMap ?? {}).find(k => source.emotionMap![k] === value);
  if (!key || !target.emotionMap) return value;
  const fallback: Record<string, string> = { wink_r: "smirk", wink_l: "smirk", cheek: "joy", smile: "joy" };
  return target.emotionMap[key] ?? target.emotionMap[fallback[key]] ?? target.emotionMap.neutral;
}

type Zone = "head" | "cheek" | "hand" | "body" | "star" | "skirt";
export function reaction(zone: Zone, count: number) {
  switch (zone) {
    case "star": return { group: "StarBeat", face: 6 };
    case "skirt": return { group: "SmoothSkirt", face: 0 };
    case "hand": return { group: "Wave", face: count % 2 ? 1 : 11 };
    case "cheek": return { group: count % 2 ? "Reach" : "ReachWink", face: 0 };
    case "head": return { group: "TapHead", face: [4, 6, 12][(count - 1) % 3] };
    case "body": return { group: count === 1 ? "TapBody" : "Jealous", face: 0 };
  }
}

export function lineReaction(text: string, face?: number) {
  // Spoken subtitles only. A deliberate negative expression takes priority over greetings.
  if (face === 10 || /我吃醋了|我生气了|やきもち焼|ヤキモチ焼/.test(text)) return { group: "Jealous", face: 0 };
  if (face === 13) return { group: "ReachWink", face: 0 };
  if (face === 7 || face === 8 || face === 9 || face === 3) return { face };
  if (/伸(?:个|一个|個|一個|个小)?懒腰|伸びをし|のびのび|ぐーっと伸び|ふわぁ|打个哈欠/.test(text)) {
    return { group: "Stretch", face: 0 };
  }
  if (face === 5) return { face };
  if (/整理(?:一下|好)?裙摆|理一理裙子|スカートを(?:直|整)/.test(text)) return { group: "SmoothSkirt", face: 0 };
  if (/让我想[想一]|我想一下|我想想|ちょっと考え|ええと[、…]|うーん[、…]/.test(text)) return { group: "Think", face: 0 };
  if (face === 6) return { face };
  if (/^(?:早安|早上好|你好呀|嗨[～！!，,]|欢迎回来|我回来啦|拜拜|再见|明天见|おはよ|こんにちは|おかえり|ただいま|またね|バイバイ|やっほ)/.test(text.trim())) {
    return { group: "Wave", face: face || 1 };
  }
  if (face == null || face === 0) {
    if (/好困|困死了|おやすみ|眠い/.test(text)) return { face: 5 };
    if (/太帅了|太酷了|好厉害|太棒了|すごーい|すごいね|すごい！|やったー/.test(text)) return { face: 6 };
    if (/眨眨眼|ウインク/.test(text)) return { face: 11 };
  }
  return { face };
}

// Use the current deformed ArtMesh, including moving hands. No GPU pixel readback.
function inside(x: number, y: number, points: Float32Array, triangles: Uint16Array) {
  for (let i = 0; i < triangles.length; i += 3) {
    const a = 2 * triangles[i], b = 2 * triangles[i + 1], c = 2 * triangles[i + 2];
    const ax = points[a] - x, ay = points[a + 1] - y;
    const bx = points[b] - x, by = points[b + 1] - y;
    const cx = points[c] - x, cy = points[c + 1] - y;
    const ab = ax * by - ay * bx, bc = bx * cy - by * cx, ca = cx * ay - cy * ax;
    if ((ab || bc || ca) && Math.min(ab, bc, ca) * Math.max(ab, bc, ca) >= 0) return true;
  }
  return false;
}

export function hitStarCat(native: CubismRuntime, u: number, v: number): Zone | null {
  const { drawables: d, canvasinfo: c } = native;
  const x = (u * c.CanvasWidth - c.CanvasOriginX) / c.PixelsPerUnit;
  const y = (c.CanvasOriginY - v * c.CanvasHeight) / c.PixelsPerUnit;
  let hit = false, skirt = false;
  for (let i = 0; i < d.ids.length; i++) {
    if (d.opacities[i] < .15 || !inside(x, y, d.vertexPositions[i], d.indices[i])) continue;
    const id = d.ids[i];
    if (/^FloatStar[LR]$/.test(id)) return "star";
    if (/^Skirt_/.test(id)) skirt = true;
    if (/^(Hand[LR]|Fist[LR]|FanPointR|ArmR_Pose_PointOut)$/.test(id)) return "hand";
    // The last phase of the lift combines the pointing hand and sleeve.
    // Track its outer end instead of turning the entire sleeve into a hand.
    if (id === "ArmR_Arc_Lift") {
      const mesh = d.vertexPositions[i];
      let left = Infinity, right = -Infinity;
      for (let j = 0; j < mesh.length; j += 2) {
        left = Math.min(left, mesh[j]);
        right = Math.max(right, mesh[j]);
      }
      if (x >= left + (right - left) * .62) return "hand";
    }
    if ((id === "FaceBase" && v >= .163) || id === "PokeHandL" ||
        (id === "ArmL_Pose_CheekPoke" && v <= .25)) return "cheek";
    if (!/^(PatHeart|FloatStar)/.test(id)) hit = true;
  }
  if (skirt) return "skirt";
  if (!hit) return null;
  return v < .23 ? "head" : "body";
}

// The rig uses a bank of mutually exclusive painted mouths. MouthOpenY=1 hides
// Mouth_Open_A and leaves the other shapes visible. Select one at draw time;
// this also keeps the original eyes, blush and brows during speech.
function mouthBank(core: CubismModel) {
  const d = core.getModel().drawables;
  const mouths = new Set<number>();
  d.ids.forEach((id, i) => { if (id.startsWith("Mouth_")) mouths.add(i); });
  const closed = d.ids.indexOf("Mouth_Closed");
  const open = d.ids.indexOf("Mouth_Open_A");
  const round = d.ids.indexOf("Mouth_O");
  const grin = d.ids.indexOf("Mouth_Grin");
  const opacity = core.getDrawableOpacity.bind(core);
  const visible = core.getDrawableDynamicFlagIsVisible.bind(core);
  let selected = -1;
  core.getDrawableOpacity = i => selected >= 0 && mouths.has(i) ? Number(i === selected) : opacity(i);
  core.getDrawableDynamicFlagIsVisible = i => selected >= 0 && mouths.has(i) ? i === selected : visible(i);
  let envelope = 0;
  return (volume: number, speaking: boolean, face: number, dt: number) => {
    envelope += (volume - envelope) * (1 - Math.exp(-dt / (volume > envelope ? 30 : 80)));
    if (!speaking) {
      envelope = 0;
      selected = -1;
    } else if (envelope < .075) {
      selected = [3, 7, 8, 9, 10].includes(face) ? -1 : closed;
    } else if ([3, 7, 8, 9, 10].includes(face) || envelope < .24) {
      selected = round;
    } else {
      selected = [2, 4, 6].includes(face) && envelope > .62 ? grin : open;
    }
  };
}

// Motions write these extra parameters into Cubism's saved base pose. Clear
// them before evaluating each frame so an interrupted gesture cannot leak.
const poseChannels = [
  "GuardL", "GuardR", "GuardFlare", "SkirtPress", "HemLift", "PoseCheek", "CheekReach", "ClenchL", "ClenchR",
  "WristL", "WristR", "ElbowL", "ElbowR", "ArmL", "ArmR", "ShoulderLift", "HipShift",
].map(key => "Param" + key);
const transient = [
  "LoveOn", "LoveFlight", "Startle", "CheekPuff", "Cheek", "LidAltL", "LidAltR",
  "ExprStar", "ExprTears", "ExprSad", "ExprStunned", "ExprJealous", "ExprSurprised",
  "BrowLForm", "BrowRForm", "BrowLY", "BrowRY", "EyeLSmile", "EyeRSmile",
  "MouthOpenY", "MouthForm", "IdleLean", "IdleDrape",
].map(key => "Param" + key).concat(poseChannels);

// Hold the settled part of TapBody (around 1.35 s). Leave blinking, hair,
// breathing and lip sync live; do not loop the initial startle or its release.
const guardPose: Record<string, number> = {
  ParamGuardL: 1, ParamGuardR: 1, ParamSkirtPress: .95, ParamGuardFlare: 0,
  // The hem has settled by the time both hands reach the cloth. A touch
  // plays the full original lift; a drag keeps it pressed until release.
  ParamHemLift: 0, ParamIdleDrape: -.047,
  ParamShoulderLift: .29, ParamHipShift: -.2, ParamStartle: -.28,
  ParamBrowLForm: 1, ParamBrowRForm: 1, ParamBrowLY: .09, ParamBrowRY: .09,
  ParamCheek: 1, ParamEyeBallY: -.5,
};

export function attachDragPose(model: Live2DModel, core: CubismModel, chibi = false) {
  const rig = model.internalModel as unknown as {
    on(event: "beforeModelUpdate", listener: () => void): void;
  };
  // Only the original Q outfit has a known blush channel without guard hands.
  const channels = Object.entries(chibi ? { ParamCheek: 1 } : guardPose);
  let held = false, start = 0, from = 0;
  const strength = (now: number) => {
    const t = Math.min(1, Math.max(0, (now - start) / (held ? 150 : 245)));
    return from + (Number(held) - from) * t * t * (3 - 2 * t);
  };
  rig.on("beforeModelUpdate", () => {
    if (!held && !from) return;
    const weight = strength(performance.now());
    if (!weight) {
      if (!held) from = 0;
      return;
    }
    if (!chibi && weight >= .5) {
      // The authored TapBody mouth is a pair of switches. The speech
      // mouth bank can still override it without freezing lip sync.
      core.setParameterValueById("ParamExprSad", 1);
      core.setParameterValueById("ParamMouthOpenY", 1);
    }
    for (const [id, target] of channels) {
      const current = core.getParameterValueById(id);
      core.setParameterValueById(id, current + (target - current) * weight);
    }
  });
  return (active: boolean) => {
    if (held === active) return;
    const now = performance.now();
    from = strength(now);
    held = active;
    start = now;
  };
}

export function attachStarCat(model: Live2DModel, core: CubismModel, info: Live2DModelInfo) {
  // pixi-live2d-display's bundled declarations omit its emitter signatures.
  const rig = model.internalModel as unknown as {
    on(event: "beforeMotionUpdate" | "beforeModelUpdate", listener: () => void): void;
    motionManager: { on(event: "motionStart" | "motionFinish", listener: (group: string) => void): void };
  };
  const poses = info.expressionOverrides!.map(pose => Object.entries(pose));
  const updateMouth = mouthBank(core);
  let lastFrame = performance.now();
  let face = 0, until = 0, volume = 0, speaking = false;
  let touchUntil = 0, lockUntil = 0, voiceMotionUntil = 0;
  let lastZone: Zone | null = null, lastTouch = -Infinity, count = 0;
  let holding = false;
  let gesture = "Idle";
  let automatic: "Think" | "Pastime" | "StarBeat" | undefined;
  const canDance = supportsStarBeat(info);
  let waitingAt: number | undefined, lastThink = -Infinity;
  // The 63 s Pastime sequence is the main resting animation. Leave a
  // short, quiet Idle bridge between performances and after interactions.
  const idleBridge = 10_000;
  let idleAfter = lastFrame + idleBridge;
  const supported = (group: string) => !info.motionGroups || info.motionGroups.includes(group);
  let lastPose: number[] | undefined;
  let release: { start: number; values: number[] } | undefined;
  const beginRelease = () => {
    if (gesture !== "Idle" && lastPose) release = { start: performance.now(), values: lastPose };
  };
  const indexOf = (value?: string | number) => {
    if (value === undefined) return undefined;
    if (typeof value === "string" && !/^\d+$/.test(value)) return info.emotionMap?.[value.toLowerCase()];
    return poses[Number(value)] ? Number(value) : undefined;
  };
  const express = (idx: number, ms: number) => {
    face = idx;
    until = performance.now() + ms;
  };
  function motion(group: string) {
    if (group !== "Idle" && (!Object.hasOwn(starMotions, group) || !supported(group))) return;
    if (group === "Idle") {
      beginRelease();
      model.stopMotions();
      gesture = "Idle";
    } else {
      // A missing motion file must not block later idle behaviour. A manual
      // interaction can replace this automatic gesture while the file loads.
      void model.motion(group, 0, 3).catch(() => false).then(started => {
        if (started === false && automatic === group) automatic = undefined;
      });
    }
  }
  const endAutomatic = () => {
    if (automatic) motion("Idle");
    automatic = undefined;
  };
  rig.motionManager.on("motionStart", (group: string) => {
    if (group !== gesture) beginRelease();
    gesture = group;
  });
  rig.motionManager.on("motionFinish", () => {
    if (gesture !== "Idle") idleAfter = performance.now() + idleBridge;
    gesture = "Idle";
    automatic = undefined;
  });
  rig.on("beforeMotionUpdate", () => {
    for (const key of transient) core.setParameterValueById(key, 0);
  });
  rig.on("beforeModelUpdate", () => {
    const now = performance.now();
    if (now > until) face = 0;
    // Pixi stops the previous motion immediately at FORCE priority. Ease its
    // hands back over a few frames while the next motion ramps up.
    if (release) {
      const t = Math.min(1, (now - release.start) / 170);
      const previous = release.values;
      if (t >= 1) release = undefined;
      else poseChannels.forEach((id, i) => core.setParameterValueById(id, previous[i], (1 - t) ** 2));
    }
    if (gesture !== "Idle") lastPose = poseChannels.map(id => core.getParameterValueById(id));
    // Eyelid alternates and mouth shapes are switches, not blend weights.
    if (face) {
      for (const [id, value] of poses[face]) core.setParameterValueById(id, value);
    }
    const mood = gesture === "Jealous" ? 10 : gesture === "TapBody" ? 3 : face;
    updateMouth(volume, speaking, mood, Math.min(120, now - lastFrame));
    lastFrame = now;
  });
  // Apply the held pose last, after the current motion and expression.
  const dragPose = attachDragPose(model, core);
  return {
    drag(active: boolean) {
      if (holding === active) return;
      holding = active;
      dragPose(active);
      idleAfter = performance.now() + idleBridge;
      if (!active) return;
      waitingAt = undefined;
      automatic = undefined;
      lastZone = null;
      touchUntil = 0;
      express(0, 0);
      motion("Idle");
    },
    // Only the desktop drives ambient gestures. Studio previews are manual.
    activity(thinking: boolean, busy: boolean, dragging: boolean, music?: MusicCue) {
      const now = performance.now();
      if (holding) return;
      const blocked = busy || dragging || thinking || speaking;
      const listening = canDance && music?.playing();
      if (automatic === "StarBeat" && (!listening || blocked)) {
        idleAfter = now + idleBridge;
        endAutomatic();
      }
      if (blocked) {
        idleAfter = now + idleBridge;
        if (automatic === "Pastime") endAutomatic();
      }
      if (!thinking || dragging || speaking) {
        waitingAt = undefined;
        if (automatic === "Think") endAutomatic();
      } else {
        waitingAt ??= now;
        if (now - waitingAt >= 1200 && now - lastThink >= 18_000 && gesture === "Idle" &&
          now >= touchUntil && supported("Think") && !automatic) {
          lastThink = now;
          automatic = "Think";
          motion("Think");
        }
      }
      if (listening && music) {
        // Allow only the ambient idle sequence to yield. A tap on the star
        // or an explicit studio preview can use StarBeat independently.
        const resting = (gesture === "Idle" && !automatic) || automatic === "Pastime";
        if (resting && !blocked && !face && now >= touchUntil &&
            now >= idleAfter - idleBridge + 900 && music.begin()) {
          automatic = "StarBeat";
          motion("StarBeat");
        }
        return;
      }
      if (now >= idleAfter && gesture === "Idle" && !automatic && !face && supported("Pastime")) {
        idleAfter = now + idleBridge;
        automatic = "Pastime";
        motion("Pastime");
      }
    },
    hit: (x: number, y: number) => hitStarCat(core.getModel(), x, y),
    touch(zone: Zone) {
      if (holding) return;
      const now = performance.now();
      if (now < lockUntil && zone === lastZone) return;
      count = zone === lastZone && now - lastTouch < 5500 ? count + 1 : 1;
      lastZone = zone;
      lastTouch = now;
      lockUntil = now + 380;
      touchUntil = now + 1750;
      automatic = undefined;
      idleAfter = now + idleBridge;
      const cue = reaction(zone, count);
      express(cue.face, cue.face >= 11 ? 850 : 1450);
      motion(cue.group);
      return count;
    },
    preview(group: string) {
      if (holding) return;
      automatic = undefined;
      idleAfter = performance.now() + idleBridge;
      lastZone = null;
      touchUntil = 0;
      express(0, 0);
      motion(group);
    },
    expression(value: string | number, preview = false) {
      if (holding) return;
      const idx = indexOf(value);
      if (idx === undefined) return;
      if (preview) {
        idleAfter = performance.now() + idleBridge;
        automatic = undefined;
        lastZone = null;
        touchUntil = 0;
        motion("Idle");
      } else if (performance.now() < touchUntil) return;
      express(idx, preview ? 3500 : 6500);
    },
    line(value: string | number | undefined, text: string, voiced: boolean, tap: boolean) {
      speaking = voiced;
      if (holding) return;
      const now = performance.now();
      idleAfter = now + idleBridge;
      endAutomatic();
      if (tap || now < touchUntil) return;
      const cue = lineReaction(text, indexOf(value));
      if (cue.group && (now >= voiceMotionUntil || (cue.group === "Jealous" && gesture !== "Jealous"))) {
        motion(cue.group);
        voiceMotionUntil = now + 5000;
      } else if (!cue.group && cue.face && gesture !== "Idle" && gesture !== "Wave") {
        motion("Idle");
      }
      if (cue.face !== undefined) {
        const hold: Record<number, number> = { 3: 1550, 4: 1650, 6: 2850, 9: 1650, 11: 780, 12: 780 };
        express(cue.face, hold[cue.face] ?? 4200);
      }
    },
    lip(value: number) { volume = value; },
    quiet() { speaking = false; volume = 0; },
  };
}
