import { connectionKind, geminiPresets } from "./modelConnection";

export const tasks = {
  watch: "视频观察与吐槽",
  anime_summary: "长期观看记忆",
  summary: "对话总结",
  review_search: "评价检索",
  peek: "主动看屏",
  transcribe: "语音转写",
  tap: "触摸回应",
};
export const foreground = { chat: "日常对话", vision: "带图对话" };
export const taskIds = Object.keys(tasks) as (keyof typeof tasks)[];
export const frontIds = Object.keys(foreground) as (keyof typeof foreground)[];
const titles = { ...foreground, ...tasks, quick: "快速回应", image: "图片生成", launch: "理解打开请求" };
const effortLabels: Record<string, string> = { auto: "自动", minimal: "最低", low: "低", medium: "中", high: "高" };

export function taskTitle(task: string): string {
  return Object.hasOwn(titles, task) ? titles[task as keyof typeof titles] : task;
}

export function effortTitle(level: string): string {
  return Object.hasOwn(effortLabels, level) ? effortLabels[level] : level || "服务决定";
}

export function duration(ms: number | null): string {
  if (ms === null || !Number.isFinite(ms) || ms < 0) return "—";
  return ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(2) + " s";
}

type Usage = { used: number | null; limit: number; limit_locked?: boolean; remaining: number };
export interface Route {
  model: string;
  effort: string;
  effort_override: string;
  effort_choices: string[];
  effort_locked: boolean;
}

export interface Snapshot {
  role_id?: string;
  foreground_endpoint?: string;
  foreground_model?: string;
  local_model?: boolean;
  ok: boolean;
  day: string;
  initiative: "quiet" | "low" | "active";
  auto_cast: boolean;
  watch_facts?: boolean;
  watch_reply?: "auto" | "observe" | "deep";
  watch_reply_model?: string;
  watch_parallels?: "natural" | "asked" | "off";
  locked: { initiative: boolean; auto_cast: boolean; watch_reply?: boolean; watch_facts?: boolean; watch_parallels?: boolean; quick_reply?: boolean };
  quick_reply?: boolean;
  quick_active?: boolean;
  destination: string;
  profile: "low" | "balanced" | "quality" | "single";
  profile_locked?: boolean;
  total: Usage;
  foreground_ready?: boolean;
  foreground?: Record<keyof typeof foreground, Route>;
  tasks: Record<keyof typeof tasks, Usage & Partial<Route> & { model: string; override: string; model_locked?: boolean }>;
}

export interface Metrics {
  role_id?: string;
  window: number;
  audio?: { task: string; calls: number; first_audio_ms: number }[];
  rows: {
    task: string;
    model: string;
    effort: string;
    calls: number;
    successes: number;
    retries: number;
    first_ms: number | null;
    total_ms: number | null;
    prompt_tokens?: number | null;
    total_tokens?: number | null;
    reported?: number;
  }[];
}

export function roleUrl(url: string, roleId?: string) {
  return roleId ? url + "?role_id=" + encodeURIComponent(roleId) : url;
}

export function modelFeatures(snapshot: Snapshot) {
  const background = Boolean(snapshot.destination);
  const local = Boolean(snapshot.local_model);
  const model = snapshot.foreground_model || snapshot.foreground?.chat.model || "";
  // Older servers only report the background destination. Never identify a
  // provider by model name: third-party APIs can reuse Gemini's aliases.
  const provider = connectionKind(snapshot.foreground_endpoint ?? snapshot.destination, local);
  const gemini = provider === "gemini";
  const geminiBackground = gemini && connectionKind(snapshot.destination, local) === "gemini";
  return {
    model, background, gemini, geminiBackground,
    chooseWatch: geminiBackground && snapshot.profile !== "single" && Boolean(snapshot.watch_reply),
    proxy: provider === "cliproxy",
    quick: gemini && model === geminiPresets[0].id && typeof snapshot.quick_reply === "boolean",
    lookup: background && !local,
  };
}

// Headless callers can read the original status without importing the UI locale.
function original(text: string, count?: number) {
  return count === undefined ? text : text.replace("{0}", String(count));
}

export function backgroundStatus(snapshot: Snapshot, t: (text: string, ...values: number[]) => string = original): string {
  if (!snapshot.ok) return t("计数不可用，后台请求已暂停");
  if (!snapshot.destination) return t("后台接口未启用");
  if (!snapshot.total.limit) return t("后台请求已关闭");
  if (!snapshot.total.remaining) return t("今日后台总额度已用完");
  const available = taskIds.map((id) => snapshot.tasks[id]).filter((task) => task.model);
  if (!available.length) return t("后台模型不可用，请检查接口和密钥");
  if (!available.some((task) => task.remaining > 0)) return t("后台任务暂无可用次数");
  return t("后台总额度还剩 {0} 次", snapshot.total.remaining);
}

export function watchStatus(snapshot: Snapshot, t: (text: string, ...values: number[]) => string = original): string {
  const task = snapshot.tasks.watch;
  if (!snapshot.ok || !snapshot.destination || !snapshot.total.remaining) return backgroundStatus(snapshot, t);
  if (!task.limit) return t("视频陪看已暂停，调高「视频观察与吐槽」的每日上限即可恢复。");
  if (!task.remaining) return t("今天的视频陪看额度已用完，明天恢复。你仍然可以主动提问。");
  if (!task.model) return t("视频陪看模型未就绪，请检查后台接口和密钥。");
  const remaining = Math.min(task.remaining, snapshot.total.remaining);
  return snapshot.initiative === "quiet"
    ? t("今天还能请求 {0} 次。静默时只观察视频内容，不主动吐槽。", remaining)
    : t("今天还能请求 {0} 次。每次观察、主动吐槽和重试各计一次，主动对话不占用这个额度。", remaining);
}

// Only send preferences editable by the user. The active model, automatic
// effort and environment overrides are server-owned, not new preferences.
export function settingsPayload(snapshot: Snapshot, fields: FormData) {
  const features = modelFeatures(snapshot);
  const routes = snapshot.foreground && { ...snapshot.foreground, ...snapshot.tasks };
  const efforts = routes && Object.fromEntries([...frontIds, ...taskIds].map((id) => {
    const route = routes[id];
    const value = fields.get(id + "-effort");
    const supported = id === "chat" || id === "vision" ? features.gemini : features.geminiBackground;
    const editable = supported && !route.effort_locked && typeof value === "string"
      && (value === "auto" || route.effort_choices?.includes(value));
    return [id, editable ? value : route.effort_override || "auto"];
  }));
  return {
    profile: snapshot.profile_locked ? snapshot.profile : fields.get("profile") ?? snapshot.profile,
    initiative: snapshot.locked.initiative ? snapshot.initiative : fields.get("initiative") ?? snapshot.initiative,
    auto_cast: !features.lookup || snapshot.locked.auto_cast ? snapshot.auto_cast : fields.has("auto_cast"),
    ...(snapshot.watch_reply && {
      watch_reply: !features.chooseWatch || snapshot.locked.watch_reply ? snapshot.watch_reply
        : fields.get("watch_reply") ?? snapshot.watch_reply,
      watch_facts: !features.lookup || snapshot.locked.watch_facts ? snapshot.watch_facts : fields.has("watch_facts"),
    }),
    ...(snapshot.watch_parallels && {
      watch_parallels: snapshot.locked.watch_parallels ? snapshot.watch_parallels
        : fields.get("watch_parallels") ?? snapshot.watch_parallels,
    }),
    ...(typeof snapshot.quick_reply === "boolean" && {
      quick_reply: !features.quick || snapshot.locked.quick_reply ? snapshot.quick_reply : fields.has("quick_reply"),
    }),
    // Both limits are required integers. The server ignores locked values,
    // and an environment limit can exceed the allowed 0–100000 range.
    limit: snapshot.total.limit_locked ? 0 : Number(fields.get("limit") ?? snapshot.total.limit),
    tasks: Object.fromEntries(taskIds.map((id) => [id, {
      model: snapshot.tasks[id].model_locked ? snapshot.tasks[id].override : String(fields.get(id) ?? snapshot.tasks[id].override).trim(),
      limit: snapshot.tasks[id].limit_locked ? 0 : Number(fields.get(id + "-limit") ?? snapshot.tasks[id].limit),
    }])),
    ...(efforts && { efforts }), // Older backends reject unrecognized fields.
  };
}
