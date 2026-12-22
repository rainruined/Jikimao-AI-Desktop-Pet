import { cliProxyBase, cloudAddressError, connectionKind, localAddressError, newConnection, roleGuard, supportsGrokDual } from "./modelConnection";
import type { LLMConfigInfo } from "../types/pet";
import { moveTo, newRole, type Catalog, type Role } from "./studio";

export type SetupChoice = "api" | "local" | "cliproxy";
export type Service = "gemini" | "grok" | "deepseek" | "custom" | "local" | "cliproxy";
export type SetupIntent = "chat" | "try" | "dismiss";

export class SetupTimeout extends Error {}

type Named = Pick<Role, "name">;
export function setupNameTaken(name: string, roles: Named[]) {
  return roles.some(role => role.name.trim().toLowerCase() === name.trim().toLowerCase());
}

// The importer derives label from the .model3.json filename even for a folder
// or ZIP. The path and generated skin ID do not belong in a character's name.
export function suggestSetupName(label: string, roles: Named[], fallback: string) {
  const base = label.replace(/\.model3\.json$/i, "").replace(/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/gu, "").trim() || fallback;
  for (let n = 1; ; n++) {
    const suffix = n === 1 ? "" : " " + n;
    const name = base.slice(0, 32 - suffix.length).replace(/[\uD800-\uDBFF]$/, "").trimEnd() + suffix;
    if (!setupNameTaken(name, roles)) return name;
  }
}

export function newSetupProfile(name: string, persona: string, model: string, fallback: string): Role {
  // New characters require a non-empty persona. Never borrow the last
  // character's settings, ID, address, model list or installed credentials.
  return moveTo({ ...newRole(), name: name.trim(), persona: persona.trim() || fallback }, model);
}

// The local service may stop responding while it loads a role. Unblock the
// modal without replaying a write or treating a late reply as a new action.
export async function awaitSetup<T>(request: Promise<T>, timeoutMs = 12000): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([request, new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new SetupTimeout()), timeoutMs);
    })]);
  } finally {
    clearTimeout(timer);
  }
}

export function setupProvider(current: LLMConfigInfo) {
  const kind = connectionKind(current.base_url, Boolean(current.local_model));
  return kind === "grok" || kind === "deepseek" || kind === "custom" ? kind : "gemini";
}

// This is a saved choice, not proof the external service is reachable. Never
// probe a provider, disclose a key or treat an inactive role as the current one.
export function hasSetupConnection(current?: LLMConfigInfo) {
  if (!current?.base_url || !current.model?.trim() || current.invalid_connection ||
      current.needs_key || current.needs_proxy_ack ||
      (current.active_role_id && current.active_role_id !== current.role_id)) return false;
  const kind = connectionKind(current.base_url, Boolean(current.local_model));
  if (kind === "cliproxy") return current.needs_proxy_ack === false;
  return kind === "local" || Boolean(current.api_key_masked);
}

export function setupConnection(service: Service, endpoint?: string, current: LLMConfigInfo | null = null) {
  const connection = newConnection(service, current,
    service === "custom" || service === "local" ? endpoint : undefined);
  return { ...connection, service, acknowledged: false };
}
export type ConnectionDraft = ReturnType<typeof setupConnection>;

export function validateConnection(draft: ConnectionDraft): string {
  const base = draft.base_url.trim();
  if (draft.service === "local") {
    const error = localAddressError(base);
    if (error) return error;
  } else if (draft.service === "cliproxy") {
    if (base !== cliProxyBase || !draft.acknowledged) return "请先阅读并确认 CLIProxy 风险声明。";
  } else {
    if (draft.service !== "custom" && connectionKind(base, false) !== draft.service)
      return "服务商和接口地址不一致，请重新选择。";
    const error = cloudAddressError(base);
    if (error) return error;
    if (!draft.api_key.trim()) return "请粘贴服务商提供的 API 密钥。";
  }
  if (!draft.model.trim()) return draft.service === "local"
    ? "请先读取并选择模型，或手动填写已加载的模型名。" : "请填写模型名称。";
  return "";
}

export function setupPayload(draft: ConnectionDraft) {
  const error = validateConnection(draft);
  if (error) throw new Error(error);
  return {
    ...(draft.role_id && { role_id: draft.role_id, remember_key: draft.service !== "cliproxy" && Boolean(draft.remember_key) }),
    ...roleGuard(draft),
    base_url: draft.base_url.trim(),
    model: draft.model.trim(),
    ...(supportsGrokDual(draft) && {grok_dual: draft.grok_dual}),
    ...(draft.service === "grok" && {grok_voice: draft.grok_voice === true}),
    api_key: draft.api_key.trim() || undefined,
    local_model: draft.service === "local",
    use_for_background: false,
    ...(draft.service === "cliproxy" && { cliproxy_acknowledged: true }),
  };
}

// The public owner follows the built-in template while the two optional
// overrides are empty. A fresh profile needs no write or socket reconnect.
export function mainRole(catalog: Catalog) {
  return catalog.active === catalog.owner ? catalog.roles.find(role => role.id === catalog.owner) : undefined;
}

// An old wizard must not reactivate the previous owner or overwrite a newer
// outfit/persona when someone changed the profile while the form was open.
export function sameSetupProfile(previous: Role, latest: Catalog) {
  const current = mainRole(latest);
  return Boolean(current && current.id === previous.id && current.name === previous.name &&
    current.selected === previous.selected && current.persona === previous.persona &&
    (current.address_as ?? "") === (previous.address_as ?? "") &&
    current.models.length === previous.models.length &&
    current.models.every((name, index) => name === previous.models[index]));
}

export function setupRole(role: Role, address: string, persona: string): Role | undefined {
  const address_as = address.trim();
  persona = persona.trim();
  if (address_as === (role.address_as ?? "") && persona === role.persona) return undefined;
  if (/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(address_as) || address_as.length > 24 || persona.length > 6000)
    throw new Error("请把称呼写在一行内，最多 24 个字。角色设定最多 6,000 字。");
  return { ...role, address_as, persona };
}
