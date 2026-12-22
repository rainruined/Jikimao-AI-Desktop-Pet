import { localVoiceEndpoint } from "./voiceInput";

export type EnrollmentInfo = {
  registered: boolean;
  available: boolean;
  required: number;
  minimum_seconds: number;
  expires_seconds: number;
};
export type EnrollmentProgress = {
  phase: "recording" | "ready" | "failed";
  count: number;
  hint: string;
};

// Both the desktop wizard and the browser fallback talk only to the local
// collector. A redirect must never carry the registration token elsewhere.
async function request<T>(url: string, body?: object, controller = new AbortController()): Promise<T> {
  if (!localVoiceEndpoint(url) || !/^https?:\/\//i.test(url)) throw new Error();
  const timer = window.setTimeout(() => controller.abort(), 8000);
  try {
    const response = await fetch(url, {
      cache: "no-store", redirect: "error", signal: controller.signal,
      ...(body && {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
        keepalive: url.endsWith("/cancel"),
      }),
    });
    if (!response.ok) throw new Error();
    return await response.json();
  } finally {
    window.clearTimeout(timer);
  }
}

export function checkEnrollment(url: string, controller: AbortController) {
  return request<EnrollmentInfo>(url, undefined, controller);
}

export function validEnrollment(info: EnrollmentInfo) {
  return typeof info.registered === "boolean" && typeof info.available === "boolean" &&
    Number.isSafeInteger(info.required) && info.required > 0 &&
    Number.isFinite(info.minimum_seconds) && info.minimum_seconds > 0 &&
    Number.isFinite(info.expires_seconds) && info.expires_seconds > 0;
}

export async function beginEnrollment(url: string, replace: boolean) {
  const result = await request<{ token: string }>(url + "/start", { confirmed: true, replace });
  if (typeof result.token !== "string" || !/^[0-9a-f]{48}$/.test(result.token)) throw new Error();
  return result.token;
}

export async function enrollmentProgress(url: string, token: string, total: number) {
  const data = await request<EnrollmentProgress>(url + "/progress", { token });
  if (data.phase === "failed") return data;
  if (!Number.isSafeInteger(data.count) || data.count < 0 ||
      !(data.phase === "ready" && data.count === total || data.phase === "recording" && data.count < total)) {
    throw new Error();
  }
  return data;
}

export async function saveEnrollment(url: string, token: string) {
  const result = await request<{ registered: boolean }>(url + "/commit", { token, confirmed: true });
  if (result.registered !== true) throw new Error();
}

export async function cancelEnrollment(url: string, token: string) {
  await request(url + "/cancel", { token });
}
