import { cliProxyBase, cloudAddressError, localAddressError, newConnection } from "./modelConnection";
import type { Catalog, Role } from "./studio";

export type SetupChoice = "api" | "local" | "cliproxy";
export type Service = "gemini" | "grok" | "custom" | "local" | "cliproxy";

export class SetupTimeout extends Error {}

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

export function setupConnection(service: Service, endpoint?: string) {
  const connection = newConnection(service, null,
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
    if (draft.service !== "custom" && base !== newConnection(draft.service, null).base_url)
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
    base_url: draft.base_url.trim(),
    model: draft.model.trim(),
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

export function setupRole(role: Role, address: string, persona: string): Role | undefined {
  const address_as = address.trim();
  persona = persona.trim();
  if (address_as === (role.address_as ?? "") && persona === role.persona) return undefined;
  if (/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}]/u.test(address_as) || address_as.length > 24 || persona.length > 6000)
    throw new Error("请把称呼写在一行内，最多 24 个字。角色设定最多 6,000 字。");
  return { ...role, address_as, persona };
}
