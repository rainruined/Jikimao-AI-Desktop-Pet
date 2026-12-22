import type {
  ChatMessageItem,
  GalleryImageItem,
  Live2DModelInfo,
  LLMConfigInfo,
  VoiceSpeakerItem,
} from "../types/pet";

function url(base: string, path: string): string {
  return `${base.replace(/\/+$/, "")}${path}`;
}

export async function fetchModels(base: string, roleId?: string): Promise<{ current: string; models: Live2DModelInfo[]; role_id?: string }> {
  const query = roleId ? "?role_id=" + encodeURIComponent(roleId) : "";
  const res = await fetch(url(base, "/api/jkm/models") + query, { cache: "no-store" });
  if (res.status === 409) throw new RoleChanged();
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  if (roleId && data.role_id !== roleId) throw new RoleChanged();
  return data;
}

// A server error may contain paths or a traceback. Only show local messages.
export class OutfitSwitchError extends Error {
  constructor(readonly status: number) {
    super(status === 400 ? "这套立绘的模型或贴图不完整，请检查立绘文件后重试。"
      : status === 404 ? "当前角色没有这套立绘，请重新打开衣橱。"
      : status === 500 ? "没能保存换装，已保留原来的立绘。请检查安装目录是否可写，稍后再试。"
      : "换装失败，请稍后再试。");
  }
}

export async function switchLive2DModel(
  base: string,
  name: string,
  persist = true,
  roleId?: string
): Promise<{ ok: boolean; model_info: Live2DModelInfo; expressions: { index: number; name: string }[]; role_id?: string }> {
  const res = await fetch(url(base, "/api/jkm/switch-model"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, persist, role_id: roleId }),
  });
  if (res.status === 409) throw new RoleChanged();
  if (!res.ok) throw new OutfitSwitchError(res.status);
  const data = await res.json();
  if (roleId && data?.role_id !== roleId) throw new RoleChanged();
  if (data?.ok !== true || data.model_info?.name !== name ||
      typeof data.model_info.url !== "string" || !data.model_info.url.trim() || !Array.isArray(data.expressions)) {
    throw new OutfitSwitchError(0);
  }
  return data;
}

export async function saveModelTransform(
  base: string,
  payload: { name: string; kScale: number; initialXshift: number; initialYshift: number }
): Promise<void> {
  const res = await fetch(url(base, "/api/jkm/model-transform"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
}

async function fetchRoleFeed(base: string, route: "gallery" | "recent-messages", limit: number, roleId?: string,
  signal?: AbortSignal) {
  const query = roleId ? "&role_id=" + encodeURIComponent(roleId) : "";
  const res = await fetch(url(base, `/api/jkm/${route}?limit=${limit}${query}`), { cache: "no-store", signal, redirect: "error" });
  if (res.status === 409) throw new RoleChanged();
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  if (roleId && data.role_id !== roleId) throw new RoleChanged();
  return data;
}

export async function fetchGallery(base: string, limit = 60, roleId?: string, signal?: AbortSignal): Promise<GalleryImageItem[]> {
  const data = await fetchRoleFeed(base, "gallery", limit, roleId, signal);
  if (!Array.isArray(data.images)) throw new Error("Missing gallery");
  return data.images;
}

export async function fetchRecentMessages(base: string, limit = 60, roleId?: string, signal?: AbortSignal): Promise<ChatMessageItem[]> {
  const data = await fetchRoleFeed(base, "recent-messages", limit, roleId, signal);
  if (!Array.isArray(data.messages)) throw new Error("Missing messages");
  return data.messages;
}

// Which line of a bilingual reply comes first. "default" stores Japanese first and shows Chinese first.
export async function fetchReplyLanguage(base: string, roleId: string, signal?: AbortSignal): Promise<string> {
  const res = await fetch(url(base, "/api/jkm/conversation-language?role_id=" + encodeURIComponent(roleId)), { signal, cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const { language } = await res.json();
  return typeof language === "string" ? language : "";
}

export async function fetchLLMConfig(base: string, signal?: AbortSignal, roleId?: string,
  expectedActive?: string): Promise<LLMConfigInfo> {
  const query = roleId ? "?role_id=" + encodeURIComponent(roleId) : "";
  const res = await fetch(url(base, "/api/jkm/llm-config" + query), { signal, cache: "no-store" });
  if (res.status === 409) throw new RoleChanged();
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const config: LLMConfigInfo = await res.json();
  if ((roleId && config.role_id !== roleId) ||
      (expectedActive && (config.active_role_id || config.role_id) !== expectedActive) ||
      (config.active_role_id && !config.connection_revision)) throw new RoleChanged();
  return config;
}

export class RoleChanged extends Error {}

export async function fetchLocalModels(
  base: string, baseUrl: string, apiKey: string, signal: AbortSignal, roleId?: string,
  guard?: Pick<LLMConfigInfo, "active_role_id" | "connection_revision">,
): Promise<string[]> {
  const res = await fetch(url(base, "/api/jkm/local-models"), {
    method: "POST", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base_url: baseUrl, api_key: apiKey.trim() || undefined, role_id: roleId,
      active_role_id: guard?.active_role_id, connection_revision: guard?.connection_revision }),
  });
  if (res.status === 409 && roleId) throw new RoleChanged();
  const data = await res.json().catch(() => null);
  if (!res.ok || !Array.isArray(data?.models)) {
    throw new Error("未能获取列表，请确认服务已启动，核对端口和密钥，或手动填写模型名。");
  }
  return data.models.filter((name: unknown) => typeof name === "string");
}

export async function updateLLMConfig(
  base: string,
  payload: {
    base_url: string; model: string; local_model: boolean; api_key?: string; use_for_background?: boolean;
    temperature?: number; cliproxy_acknowledged?: boolean; role_id?: string; remember_key?: boolean;
    active_role_id?: string; connection_revision?: string; grok_dual?: boolean; grok_voice?: boolean;
  },
): Promise<LLMConfigInfo> {
  const res = await fetch(url(base, "/api/jkm/llm-config"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.status === 409 && payload.role_id) throw new RoleChanged();
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const updated = await res.json();
  if (payload.role_id && updated.role_id !== payload.role_id) throw new RoleChanged();
  if (payload.active_role_id && (updated.active_role_id !== payload.active_role_id ||
      !updated.connection_revision)) throw new RoleChanged();
  return updated;
}

export async function fetchVoiceSpeakers(
  base: string
): Promise<{ current: number; speakers: VoiceSpeakerItem[] }> {
  const res = await fetch(url(base, "/api/jkm/voice-speakers"));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function setVoiceSpeaker(base: string, speaker: number): Promise<void> {
  const res = await fetch(url(base, "/api/jkm/voice-speaker"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ speaker }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
}
