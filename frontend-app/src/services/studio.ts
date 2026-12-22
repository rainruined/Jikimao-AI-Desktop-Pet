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
  default_addresses?: Record<string, string>;
  roles: Role[];
  models: Outfit[];
}
export interface Binding {
  model: string;
  label: string;
  emotions: Record<string, number>;
  touch: { head: string; body: string };
}

// Who is listed and who can still come back. Names only, never a persona.
export interface DeletedRole { id: string; name: string; days_left: number }
export interface Roster { active: string; owner: string; keep_days: number; deleted: DeletedRole[]; name?: string }
async function roster(base: string, action: string, body?: unknown): Promise<Roster> {
  const data = await studioRequest<Roster>(base, "/" + action, body);
  if (!data || typeof data.owner !== "string" || !Array.isArray(data.deleted)) throw Error("服务暂时无法完成操作，请检查模型文件后重试。");
  return data;
}
export const fetchRoster = (base: string) => roster(base, "roster");
export const changeRoster = (base: string, action: "delete" | "restore" | "erase", role: string, active: string) =>
  roster(base, action, { role_id: role, active_role_id: active });

export const emotionLabels: Record<string, string> = {
  neutral: "自然", joy: "开心", anger: "生气", sadness: "难过", surprise: "惊讶", sleepy: "困倦", blush: "害羞",
};

export function bindingFor(m: Outfit): Binding {
  const emotions = Object.fromEntries(Object.entries(m.emotionMap ?? {})
    .filter(([key]) => Object.hasOwn(emotionLabels, key)));
  return { model: m.name, label: m.label, emotions,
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

// Both the studio and first-run setup use the desktop file picker. Keep the
// local path out of the profile, preview and error UI.
export async function pickLive2D(base: string, folder: boolean) {
  if (!window.petApi?.selectLive2D) throw Error("请从桌面快捷方式重新启动极其猫。");
  const path = await window.petApi.selectLive2D(folder);
  if (!path) return;
  return studioRequest<{ item: Outfit; reused: boolean }>(base, "/import", { path });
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

export function defaultAddressFor(data: Catalog, roleId: string) {
  if (!roleId) return "";
  const byRole = data.default_addresses;
  if (byRole && Object.hasOwn(byRole, roleId)) return byRole[roleId];
  // Older catalogs only knew the built-in character's default. Never
  // substitute that value for a new or unrelated character.
  return !byRole && roleId === data.owner ? data.default_address ?? "" : "";
}

export function moveTo(role: Role, model: string): Role {
  return { ...role, selected: model, models: Array.from(new Set([...role.models, model])) };
}

export function newRole(): Role {
  return { id: "", name: "", persona: "", address_as: "", models: [], selected: "" };
}

// Keep this list aligned with tools/public_live2d.json and RoleStudio.
// A name, a wardrobe group, or a label alone can also describe a private rig.
const starterUrls = new Map([
  ["StarCat_Reactions", "/live2d-models/StarCat_Reactions/StarCat_Reactions.model3.json"],
  ["jikimao", "/live2d-models/jikimao/Gemini_Chan.model3.json"],
  ["jikimao_orbit", "builtin:orbit"],
]);

export function starterOutfits(models: Outfit[], draft: Role, hasCore: boolean): Outfit[] {
  if (draft.id || draft.models.length > 1) return [];
  const choices: Outfit[] = [];
  for (const [id, url] of starterUrls) {
    if (!hasCore && url !== "builtin:orbit") continue;
    const matches = models.filter(item => item.name === id);
    const [item] = matches;
    if (matches.length === 1 && (item.imported === undefined || item.imported === false) && item.url === url) choices.push(item);
  }
  // Swapping a starter is safe only while no personal outfit has been linked.
  return draft.models.length && !choices.some(item => item.name === draft.models[0]) ? [] : choices;
}

// The service lists installed files once for all profiles. Only memberships
// in the currently edited draft may enter its preview or contact sheet.
export function wardrobeFor(models: Outfit[], membership: string[]) {
  const installed = new Map(models.map(m => [m.name, m]));
  return [...new Set(membership)].flatMap(id => {
    const item = installed.get(id);
    return item ? [item] : [];
  });
}

// Recover imports left by a discarded draft. An outfit shared by two saved
// characters stays with the other character when this draft unlinks it.
export function unassignedOutfits(data: Catalog, draft: Role) {
  const linked = new Set(draft.models);
  for (const saved of data.roles) {
    if (draft.id && saved.id === draft.id) continue;
    for (const id of saved.models) linked.add(id);
  }
  return data.models.filter(item => !linked.has(item.name));
}
