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

export async function fetchModels(base: string): Promise<{ current: string; models: Live2DModelInfo[] }> {
  const res = await fetch(url(base, "/api/jkm/models"));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function switchLive2DModel(
  base: string,
  name: string,
  persist = true
): Promise<{ ok: boolean; model_info: Live2DModelInfo; expressions: { index: number; name: string }[] }> {
  const res = await fetch(url(base, "/api/jkm/switch-model"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, persist }),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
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

export async function fetchGallery(base: string, limit = 60): Promise<GalleryImageItem[]> {
  const res = await fetch(url(base, `/api/jkm/gallery?limit=${limit}`));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.images || [];
}

export async function fetchRecentMessages(base: string, limit = 60): Promise<ChatMessageItem[]> {
  const res = await fetch(url(base, `/api/jkm/recent-messages?limit=${limit}`));
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  return data.messages || [];
}

export async function fetchLLMConfig(base: string, signal?: AbortSignal): Promise<LLMConfigInfo> {
  const res = await fetch(url(base, "/api/jkm/llm-config"), { signal, cache: "no-store" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLocalModels(
  base: string, baseUrl: string, apiKey: string, signal: AbortSignal,
): Promise<string[]> {
  const res = await fetch(url(base, "/api/jkm/local-models"), {
    method: "POST", signal,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ base_url: baseUrl, api_key: apiKey.trim() || undefined }),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok || !Array.isArray(data?.models)) {
    throw new Error("未能获取列表，请确认服务已启动，核对端口和密钥，或手动填写模型名。");
  }
  return data.models.filter((name: unknown) => typeof name === "string");
}

export async function updateLLMConfig(
  base: string,
  payload: { base_url: string; model: string; local_model: boolean; api_key?: string; use_for_background?: boolean; temperature?: number; cliproxy_acknowledged?: boolean }
): Promise<LLMConfigInfo> {
  const res = await fetch(url(base, "/api/jkm/llm-config"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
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
