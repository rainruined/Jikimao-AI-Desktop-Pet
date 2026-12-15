import type { Live2DModelInfo, ModelExpression } from "../types/pet";

export interface Outfit extends Live2DModelInfo {
  label: string;
  expressions: ModelExpression[];
  motions: string[];
}
export interface Role {
  id: string;
  name: string;
  persona: string;
  address_as?: string;
  models: string[];
  selected: string;
}
export interface Catalog {
  active: string;
  owner: string;
  default_persona?: string;
  default_address?: string;
  roles: Role[];
  models: Outfit[];
}
export interface Binding {
  model: string;
  label: string;
  emotions: Record<string, number>;
  touch: { head: string; body: string };
}

export const emotionLabels: Record<string, string> = {
  neutral: "自然", joy: "开心", anger: "生气", sadness: "难过", surprise: "惊讶", sleepy: "困倦", blush: "害羞",
};

export function bindingFor(m: Outfit): Binding {
  return { model: m.name, label: m.label, emotions: { ...m.emotionMap },
    touch: { head: "", body: "", ...m.touch } };
}

export async function studioRequest<T>(base: string, action = "", body?: unknown): Promise<T> {
  if (!/^http:\/\/127\.0\.0\.1:\d+\/?$/.test(base)) throw Error("请连接本机桌面服务。");
  const res = await fetch(base.replace(/\/$/, "") + "/api/jkm/studio" + action,
    body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : { cache: "no-store" });
  if (!res.ok) {
    const msg = (await res.json().catch(() => ({}))).detail;
    throw Error(typeof msg === "string" ? msg : res.status === 404
      ? "请退出极其猫后，从桌面快捷方式重新启动新版服务。" : "服务暂时无法完成操作，请检查模型文件后重试。");
  }
  return res.json();
}

// Present the portable default as editable text. An unchanged default should
// keep following the template, without copying it to the user's local profile.
export function roleDraft(data: Catalog, role: Role): Role {
  if (role.id !== data.owner || role.persona) return role;
  return { ...role, persona: data.default_persona ?? "" };
}

export function roleForSave(data: Catalog, draft: Role): Role {
  if (draft.id !== data.owner || draft.persona.trim() !== data.default_persona?.trim()) return draft;
  return { ...draft, persona: "" };
}

export function moveTo(role: Role, model: string): Role {
  return { ...role, selected: model, models: Array.from(new Set([...role.models, model])) };
}
