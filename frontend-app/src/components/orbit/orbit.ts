import type { Live2DModelInfo } from "../../types/pet";
import type { MusicCue } from "../../services/musicDance";

import { createSprite, type Frame, type Zone } from "./sprite";
export { portrait as orbitThumbnail, type Zone } from "./sprite";

export const isOrbit = (model?: Live2DModelInfo | null) =>
  model?.name === "jikimao_orbit" && model.url === "builtin:orbit" && !model.imported;
export const hasCore = () => Boolean((window as Window & { Live2DCubismCore?: unknown }).Live2DCubismCore);
export const coreHint = "未找到 Live2D Cubism Core。请将获授权的 live2dcubismcore.min.js 放入 client/resources/app/dist/libs 文件夹并重启。极其猫可直接使用。";

const expressions = [
  "idle", "smile", "anger", "surprise", "joy", "sleepy",
  "blush", "sadness", "star", "wink", "think",
] as const satisfies readonly Frame[];
const faces: Record<string, number> = {
  neutral: 0, smile: 1, anger: 2, surprise: 3, joy: 4, sleepy: 5, blush: 6,
  sadness: 7, star: 8, wink: 9, think: 10, wink_l: 9, wink_r: 9,
};
const round = (n: number) => Math.round(n * 100) / 100;
const clamp = (n: number, max = 1) => Math.max(-max, Math.min(max, n));
const envelope = (p: number) => p > 0 && p < 1 ? Math.sin(Math.PI * p) : 0;

/** Each instance owns one canvas and one animation clock, including in the studio. */
export function animateCat(root: HTMLElement, thinking: () => boolean, getMusic?: () => MusicCue | undefined) {
  const sprite = createSprite(root);
  const reduce = matchMedia("(prefers-reduced-motion: reduce)");
  let face = 0, until = 0, lookX = 0, lookY = 0, glance = 0, x = 0, y = 0;
  let hold = false, swing = 0, speed = 0, lift = 0, lip = 0, jaw = 0, talk = 0;
  let pet = -3000, hop = -3000, wave = -3000, swish = -3000;
  let swayAt = -Infinity, rock = 0, speaking = false;
  let frame = 0, last = 0, blinkAt = performance.now() + 1800 + Math.random() * 1800;

  function expression(value: number | string, preview = false) {
    const n = typeof value === "number" ? value : faces[value.toLowerCase()] ?? Number(value);
    face = Number.isInteger(n) && n >= 0 && n <= 10 ? n : 0;
    until = performance.now() + (preview ? 3400 : face === 9 ? 850 : 5500);
  }
  function motion(group: string) {
    const now = performance.now();
    switch (group) {
      case "摸摸头": case "TapHead": pet = now; break;
      case "轻轻跳": case "TapBody": hop = now; break;
      case "挥爪": case "打招呼": case "Wave": wave = now; break;
      case "甩尾巴": swish = now; break;
      case "打瞌睡": expression(5, true); break;
      case "回到待机": case "Idle":
        until = 0;
        pet = hop = wave = swish = -3000;
        break;
    }
  }

  function step(now: number) {
    frame = requestAnimationFrame(step);
    const busy = hold || lip > .01 || talk > now || now - Math.max(pet, hop, wave, swish) < 1550;
    if (now - last < (busy ? 16 : 37)) return;
    const dt = Math.min(.05, Math.max(0, (now - last) * .001));
    last = now;
    const t = now * .001;
    const motion = reduce.matches ? 0 : 1;
    const drift = motion * Math.sin(t * 2.2);
    const cuddle = envelope((now - pet) / 1320);
    const bounce = (now - hop) / 530;
    const jump = bounce >= .1 && bounce <= .92 ? 1 - ((bounce - .51) / .41) ** 2 : 0;
    const sway = envelope((now - swish) / 1510) * Math.sin((now - swish) * .014);
    const paw = envelope((now - wave) / 1470) * Math.sin((now - wave) * .017);
    const f = cuddle > .16 ? 4 : jump > .05 ? 3 : now < until ? face : thinking() ? 10 : 0;
    const music = getMusic?.();
    if (!music?.playing() || reduce.matches || busy || speaking || f || thinking()) {
      swayAt = -Infinity;
    } else if (now - swayAt >= 5600 && music.begin()) {
      swayAt = now;
    }
    const phase = (now - swayAt) / 5600;
    const target = phase < 1 ? envelope(phase) * Math.sin(phase * 10 * Math.PI) : 0;
    rock += (target - rock) * (1 - Math.exp(-dt * 21));
    const sleepy = f === 5;
    const peek = f === 10;
    const shy = f === 6;
    const gaze = now < glance && !hold;
    const ease = 1 - Math.exp(-dt * 9);
    x += ((gaze ? lookX : peek ? .58 : 0) - x) * ease;
    y += ((gaze ? lookY : peek ? -.68 : shy ? .5 : 0) - y) * ease;
    lift += ((hold ? 1 : 0) - lift) * ease;
    // A damped pendulum carries a little momentum after a fast drag stops.
    speed -= (86 * swing + 13 * speed) * dt;
    swing = clamp(swing + speed * dt, 10);
    const tilt = motion * (swing + lift * Math.sin(t * 6) * 3);
    if (now - blinkAt > 185) blinkAt = now + 2350 + Math.random() * 3400;
    const blink = envelope((now - blinkAt) / 185);
    const silent = now < talk ? .73 * Math.abs(Math.sin(21 * t)) : 0;
    jaw += (Math.max(lip, silent) - jaw) * (1 - Math.exp(-dt * 25));

    let pose: Frame = expressions[f];
    if (now - wave < 1470 && !cuddle && !jump) {
      pose = motion && paw < .1 ? "waveLow" : "wave";
    } else if (Math.abs(sway) > .16 && !f) {
      pose = sway > 0 ? "tail" : "tailReverse";
    } else if (!cuddle && !jump && jaw > .16) {
      pose = jaw > .46 ? "talk" : "talkSmall";
    } else if (!f) {
      if (blink > 0) pose = blink > .6 ? "blink" : "blinkHalf";
      else if (Math.abs(x) > .29 && Math.abs(x) >= Math.abs(y)) pose = x < 0 ? "gazeLeft" : "gazeRight";
      else if (Math.abs(y) > .33) pose = y < 0 ? "gazeUp" : "gazeDown";
    }
    const lean = tilt + motion * (3.8 * rock - 1.6 * x + .44 * drift - 4 * cuddle
      + 1.6 * paw + 1.3 * sway + (peek ? -3 : shy ? 2 : 0));
    const rise = motion * (-5.4 * jump + .85 * envelope(bounce / .16) + .95 * cuddle
      + (sleepy ? .7 : 0) - .29 * drift + .18 * y - .6 * Math.abs(rock));
    sprite.draw(pose, round(lean), round(rise));
  }
  step(performance.now());
  return {
    expression, motion, zoneAt: sprite.zoneAt,
    gaze(nx: number, ny: number) {
      lookX = clamp(nx); lookY = clamp(ny);
      glance = performance.now() + 1300;
    },
    drag(active: boolean, dx = 0) {
      hold = active;
      if (active) speed = clamp(speed + dx * 1.7, 90);
    },
    touch(zone: Zone) {
      motion(zone === "head" ? "摸摸头" : zone === "tail" ? "甩尾巴" : "轻轻跳");
    },
    speak(value: number | string | undefined, text: string, voiced: boolean) {
      if (value !== undefined) expression(value);
      speaking = voiced;
      talk = voiced ? 0 : performance.now() + Math.min(4400, text.length * 80);
    },
    lip(value: number) { lip = Number.isFinite(value) ? Math.max(0, clamp(value)) : 0; },
    quiet() { speaking = false; lip = talk = 0; },
    dispose() { cancelAnimationFrame(frame); },
  };
}

export type Cat = ReturnType<typeof animateCat>;
