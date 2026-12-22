import type { PetSettings } from "../types/pet";

const PORT = window.petApi?.localPort || (window.petApi?.previewMode ? 12493 : 12393);
const SETTINGS_KEY = "jikimao-pet-settings-v1";

export const DEFAULT_SETTINGS: PetSettings = {
  backendHttpUrl: `http://127.0.0.1:${PORT}`,
  backendWsUrl: `ws://127.0.0.1:${PORT}/client-ws`,
  volume: 1.0,
  positiveSpeechThreshold: 55,
  negativeSpeechThreshold: 35,
  redemptionFrames: 36,
  autoStartMic: !window.petApi?.localPort || window.petApi.micAtStart === true,
  ownerOnly: true,
  voiceMargin: 0,
  showFloatingPill: true,
  musicDance: true,
  colorMode: "system",
};

export function loadSettings(): PetSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return { ...DEFAULT_SETTINGS };
    const parsed = JSON.parse(raw);
    // v1 recorded a hard-coded false before users had a launch preference.
    // Migrate just this field, preserving VAD, voiceprint and interface settings.
    const next = { ...DEFAULT_SETTINGS, ...parsed };
    if (typeof next.musicDance !== "boolean") next.musicDance = DEFAULT_SETTINGS.musicDance;
    if (!["system", "light", "dark"].includes(next.colorMode)) next.colorMode = DEFAULT_SETTINGS.colorMode;
    // Retired microphone effects must not survive a settings import.
    delete next.soundReactions;
    // A new portable launch owns a fresh port. Never reuse a saved connection.
    if (window.petApi?.localPort) {
      next.backendHttpUrl = DEFAULT_SETTINGS.backendHttpUrl;
      next.backendWsUrl = DEFAULT_SETTINGS.backendWsUrl;
    }
    if (parsed?.micStartupVersion !== 2 || typeof parsed.autoStartMic !== "boolean") {
      next.autoStartMic = DEFAULT_SETTINGS.autoStartMic;
      saveSettings(next);
    }
    return next;
  } catch {
    return { ...DEFAULT_SETTINGS };
  }
}

export function saveSettings(next: PetSettings): void {
  try {
    localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...next, micStartupVersion: 2 }));
  } catch {
    // ignore storage errors
  }
}

export function resolveBackendUrl(baseHttpUrl: string, path: string): string {
  if (!path) return "";
  if (/^https?:\/\//i.test(path)) return path;
  const cleanBase = baseHttpUrl.replace(/\/+$/, "");
  const cleanPath = path.startsWith("/") ? path : `/${path}`;
  return `${cleanBase}${cleanPath}`;
}

export function loadModelPosition(modelName: string): { x: number; y: number; scale?: number } | null {
  try {
    const raw = localStorage.getItem(`jikimao-pos:${modelName}`);
    if (!raw) return null;
    const p = JSON.parse(raw);
    if (p && Number.isFinite(p.x) && Number.isFinite(p.y)) return p;
  } catch {
    // ignore
  }
  return null;
}

export function saveModelPosition(modelName: string, pos: { x: number; y: number; scale?: number }): void {
  try {
    localStorage.setItem(`jikimao-pos:${modelName}`, JSON.stringify(pos));
  } catch {
    // ignore
  }
}
