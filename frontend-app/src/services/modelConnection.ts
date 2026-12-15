import type { LLMConfigInfo } from "../types/pet";

export const geminiBase = "https://generativelanguage.googleapis.com/v1beta/openai";
export const grokBase = "https://api.x.ai/v1";
export const cliProxyBase = "http://127.0.0.1:8317/v1";
export const cliProxyModel = "gemini-3.8-flash";

export const localPresets = [
  { name: "Ollama", url: "http://127.0.0.1:11434/v1" },
  { name: "LM Studio", url: "http://127.0.0.1:1234/v1" },
  { name: "llama.cpp", url: "http://127.0.0.1:8080/v1" },
];

export function connectionKind(base: string, local: boolean) {
  if (local) return "local";
  const root = base.trim().replace(/\/+$/, "");
  if (root === cliProxyBase) return "cliproxy";
  return root === geminiBase ? "gemini" : root === grokBase ? "grok" : "custom";
}

export function newConnection(kind: string, current: LLMConfigInfo | null, url?: string) {
  // Always start a new provider without typed credentials or background consent.
  const local = kind === "local";
  const saved = current && connectionKind(current.base_url, Boolean(current.local_model)) === kind
    ? current : null;
  const base = url ?? saved?.base_url ?? (local ? localPresets[0].url
    : kind === "gemini" ? geminiBase : kind === "grok" ? grokBase : kind === "cliproxy" ? cliProxyBase : "");
  const model = saved?.base_url === base ? saved.model
    : kind === "gemini" ? "gemini-3.8-flash" : kind === "grok" ? "grok-4.6"
    : kind === "cliproxy" ? cliProxyModel : "";
  return { local_model: local, base_url: base, model, api_key: "", use_for_background: false };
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
  return {
    base_url: current.base_url,
    model: current.model,
    local_model: local,
    api_key: "",
    temperature: current.temperature ?? 0.8,
    cliproxy_acknowledged: false,
    use_for_background: connectionKind(current.base_url, local) !== "cliproxy" && Boolean(current.use_for_background),
  };
}

export function matchesKey(draft: ModelDraft, current: LLMConfigInfo) {
  return current.base_url === draft.base_url.trim().replace(/\/+$/, "") &&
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
  const kind = connectionKind(draft.base_url, draft.local_model);
  if (kind === "local") {
    if (current.local_model === undefined) return "请先更新桌宠，本次连接不支持本机模型设置。";
    const error = localAddressError(draft.base_url);
    if (error) return error;
  } else if (kind === "cliproxy") {
    if (!draft.cliproxy_acknowledged) return "请先阅读并确认 CLIProxy 风险声明。";
  } else {
    if (!draft.base_url.trim()) return "请填写服务商提供的接口地址。";
    if (kind === "custom" && portable) {
      const error = cloudAddressError(draft.base_url);
      if (error) return error;
    }
    if ((kind !== "custom" || portable) && !draft.api_key.trim() && !matchesKey(draft, current)) {
      return "请填写此服务的 API 密钥。";
    }
  }
  return draft.model.trim() ? "" : draft.local_model ? "请获取模型列表或手动填写已加载的模型名。" : "请填写模型名称。";
}

export function modelPayload(draft: ModelDraft) {
  const proxy = connectionKind(draft.base_url, draft.local_model) === "cliproxy";
  if (proxy && !draft.cliproxy_acknowledged) throw new Error("尚未确认 CLIProxy 风险。");
  return {
    base_url: draft.base_url.trim(),
    model: draft.model.trim(),
    local_model: draft.local_model,
    api_key: draft.api_key.trim() || undefined,
    temperature: draft.temperature,
    use_for_background: !proxy && draft.use_for_background,
    ...(proxy && {cliproxy_acknowledged: draft.cliproxy_acknowledged}),
  };
}
