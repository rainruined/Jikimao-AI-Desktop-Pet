import type { LLMConfigInfo } from "../types/pet";

export const geminiBase = "https://generativelanguage.googleapis.com/v1beta/openai";
export const grokBase = "https://api.x.ai/v1";
export const deepseekBase = "https://api.deepseek.com";
export const deepseekPresets = [
  { name: "Flash", id: "deepseek-flash" },
  { name: "V4 Pro", id: "deepseek-v4-pro" },
] as const;
export const cliProxyBase = "http://127.0.0.1:8317/v1";
export const cliProxyModel = "gemini-3.8-flash";
export const invalidConnectionHint = "角色连接存档损坏或无法读取。请先退出桌宠，备份 characters/connections.local.json，再用此前可用的备份恢复这个文件。";

export const geminiPresets = [
  { name: "3.8 Flash", id: "gemini-3.8-flash" },
  { name: "Helium", id: "gemini-helium" },
] as const;

export const localPresets = [
  { name: "Ollama", url: "http://127.0.0.1:11434/v1" },
  { name: "LM Studio", url: "http://127.0.0.1:1234/v1" },
  { name: "llama.cpp", url: "http://127.0.0.1:8080/v1" },
];

export function connectionKind(base: string, local: boolean) {
  if (local) return "local";
  const root = base.trim().replace(/\/+$/, "");
  if (root === cliProxyBase) return "cliproxy";
  if (root === deepseekBase || root === deepseekBase + "/v1") return "deepseek";
  return root === geminiBase ? "gemini" : root === grokBase ? "grok" : "custom";
}

export function supportsGrokDual({base_url, local_model, model}: Pick<LLMConfigInfo, "base_url" | "local_model" | "model">) {
  return connectionKind(base_url, Boolean(local_model)) === "grok" && /^grok-4\.7(?:-latest)?$/.test(model.trim());
}

// An unsaved character has no model on its card. Offer a usable draft when
// opening the form without assigning a connection or copying a key.
function initialModel(kind: string, saved?: LLMConfigInfo | null) {
  return saved?.model || (kind === "gemini" ? geminiPresets[0].id : kind === "grok" ? "grok-4.7"
    : kind === "deepseek" ? deepseekPresets[0].id : kind === "cliproxy" ? cliProxyModel : "");
}

function dualChoice(kind: string, saved?: LLMConfigInfo | null) {
  return kind === "grok" && (!saved || !supportsGrokDual(saved) || saved.grok_dual !== false);
}

// Microphone upload requires this character's own explicit xAI preference.
// A new character can have a suggested API endpoint but no saved model.
function voiceChoice(kind: string, saved?: LLMConfigInfo | null) {
  return kind === "grok" && saved?.grok_voice === true && Boolean(saved.model?.trim());
}

// Anchor requests to the role shown when the form opened. Never look up a
// replacement ID when submitting a draft or following a late UI response.
type RoleFields = Pick<LLMConfigInfo, "role_id" | "remember_key" | "active_role_id" | "connection_revision">;

export function roleGuard(fields: RoleFields) {
  const {active_role_id, connection_revision} = fields;
  return active_role_id && connection_revision ? {active_role_id, connection_revision} : {};
}

function roleFields(current: LLMConfigInfo | null, remember = false): RoleFields {
  if (!current?.role_id) return {};
  return { role_id: current.role_id, ...roleGuard(current), remember_key: Boolean(current.can_remember_key && remember) };
}

export function newConnection(kind: string, current: LLMConfigInfo | null, url?: string) {
  // Always start a new provider without typed credentials or background consent.
  const local = kind === "local";
  const saved = current && connectionKind(current.base_url, Boolean(current.local_model)) === kind
    ? current : null;
  const base = url ?? saved?.base_url ?? (local ? localPresets[0].url
    : kind === "gemini" ? geminiBase : kind === "grok" ? grokBase : kind === "deepseek" ? deepseekBase
    : kind === "cliproxy" ? cliProxyBase : "");
  const same = saved?.base_url === base ? saved : null;
  return { ...roleFields(current), local_model: local, base_url: base, model: initialModel(kind, same),
    grok_dual: dualChoice(kind, same), grok_voice: voiceChoice(kind, same), api_key: "", use_for_background: false };
}

export function cloudAddressError(base: string) {
  const raw = base.trim();
  try {
    const url = new URL(raw);
    if (url.port === "8317") return "8317 是 CLIProxy 端口，请先阅读「CLIProxy」风险说明。";
    if (!/^https:\/\/[^/]/i.test(raw) || /[\s\\@?#]|\/\.{1,2}(?:\/|$)/.test(raw) ||
        raw.length > 2048 || url.port === "0" || url.username || url.password || url.search || url.hash) {
      return "请填写完整的 HTTPS 服务地址，密钥请单独填写。";
    }
    if (/^(?:localhost\.?$|127\.|\[::1\]$|\[::ffff:7f)/i.test(url.hostname)) {
      return "连接电脑上的模型，请选择「本机部署」。";
    }
    return "";
  } catch {
    return "请填写服务商提供的完整 HTTPS 地址。";
  }
}

export function localAddressError(base: string) {
  const url = base.trim().replace(/\/+$/, "");
  const local = /^https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})(?:\/[A-Za-z0-9_.~-]+)*$/i.exec(url);
  if (!local || Number(local[1]) < 1 || Number(local[1]) > 65535 || /\/\.\.?(?:\/|$)/.test(url)) {
    return "请填写本机回环地址和端口，例如 http://127.0.0.1:11434/v1";
  }
  if (Number(local[1]) === 8317) return "8317 是 CLIProxy 端口，请先阅读「CLIProxy」风险说明。";
  return "";
}

export type ModelDraft = ReturnType<typeof newConnection> & {
  cliproxy_acknowledged: boolean;
  temperature: number;
};

export function editConnection(current: LLMConfigInfo): ModelDraft {
  const local = Boolean(current.local_model);
  const kind = connectionKind(current.base_url, local);
  const proxy = kind === "cliproxy";
  return {
    ...roleFields(current, !proxy && Boolean(current.remember_key && current.api_key_masked)),
    base_url: current.base_url,
    model: initialModel(kind, current),
    grok_dual: dualChoice(kind, current),
    grok_voice: voiceChoice(kind, current),
    local_model: local,
    api_key: "",
    temperature: current.temperature ?? 0.8,
    cliproxy_acknowledged: false,
    use_for_background: !proxy && Boolean(current.use_for_background),
  };
}

export function matchesKey(draft: ModelDraft, current: LLMConfigInfo) {
  return current.role_id === draft.role_id && current.base_url === draft.base_url.trim().replace(/\/+$/, "") &&
    Boolean(current.local_model) === draft.local_model && Boolean(current.api_key_masked);
}

// A change of destination always starts with a blank key and fresh consent.
export function changeDestination(draft: ModelDraft, current: LLMConfigInfo, kind: string, url?: string): ModelDraft {
  return {
    ...newConnection(kind, current, url),
    temperature: draft.temperature,
    cliproxy_acknowledged: false,
  };
}

export function validateModelSettings(draft: ModelDraft, current: LLMConfigInfo, portable: boolean) {
  if (current.invalid_connection) return invalidConnectionHint;
  if (draft.role_id !== current.role_id || draft.active_role_id !== current.active_role_id ||
      draft.connection_revision !== current.connection_revision) return "角色已切换，请重新设置连接。";
  const kind = connectionKind(draft.base_url, draft.local_model);
  const requireCloudKey = portable || Boolean(current.role_id) || kind !== "custom";
  if (kind === "local") {
    if (current.local_model === undefined) return "请先更新桌宠，本次连接不支持本机模型设置。";
    const error = localAddressError(draft.base_url);
    if (error) return error;
  } else if (kind === "cliproxy") {
    if (!draft.cliproxy_acknowledged) return "请先阅读并确认 CLIProxy 风险声明。";
  } else {
    if (!draft.base_url.trim()) return "请填写服务商提供的接口地址。";
    if (kind === "custom" && requireCloudKey) {
      const error = cloudAddressError(draft.base_url);
      if (error) return error;
    }
    if (requireCloudKey && !draft.api_key.trim() && !matchesKey(draft, current)) {
      return "请填写此服务的 API 密钥。";
    }
  }
  return draft.model.trim() ? "" : draft.local_model ? "请获取模型列表或手动填写已加载的模型名。" : "请填写模型名称。";
}

export function modelPayload(draft: ModelDraft) {
  const kind = connectionKind(draft.base_url, draft.local_model);
  const proxy = kind === "cliproxy";
  if (proxy && !draft.cliproxy_acknowledged) throw new Error("尚未确认 CLIProxy 风险。");
  return {
    ...roleGuard(draft),
    ...(draft.role_id && {role_id: draft.role_id, remember_key: !proxy && Boolean(draft.remember_key)}),
    base_url: draft.base_url.trim(),
    model: draft.model.trim(),
    ...(supportsGrokDual(draft) && {grok_dual: draft.grok_dual}),
    ...(kind === "grok" && {grok_voice: draft.grok_voice === true}),
    local_model: draft.local_model,
    api_key: draft.api_key.trim() || undefined,
    temperature: draft.temperature,
    use_for_background: !proxy && draft.use_for_background,
    ...(proxy && {cliproxy_acknowledged: draft.cliproxy_acknowledged}),
  };
}
