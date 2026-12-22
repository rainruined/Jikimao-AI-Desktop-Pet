// The server sends pictures in the silent audio queue to preserve spoken order.
// Never parse chat HTML or use an arbitrary URL supplied by a model as an image.
const generatedPath = /^\/generated-images\/\d{8}_\d{6}(?:_[a-f0-9]{24}_[a-f0-9]{32})?\.(?:png|jpe?g|webp)$/;
const imageTag = /^<img class="jikimao-img" src="([^"]+)" alt="([^"]+)">$/;

export function generatedImageUrl(base: string, src: unknown, name: unknown): string | null {
  if (typeof src !== "string" || typeof name !== "string") return null;
  const local = base.replace(/\/+$/, "");
  if (!/^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\]):[1-9]\d{0,4}$/.test(local)) return null;
  const path = "/generated-images/" + name;
  if (!generatedPath.test(path) || (src !== path && src !== local + path)) return null;
  return local + path;
}

export function pictureMessage(base: string, text: string): string | null {
  const match = imageTag.exec(text.trim());
  return match ? generatedImageUrl(base, match[1], match[2]) : null;
}

const pending = new Map([
  ["open_app", "正在查找应用…"],
  ["open_url", "正在检查网址…"],
  ["search_web", "正在准备搜索…"],
  ["web_search", "联网查资料…"],
  ["confirm_pending_action", "正在核对确认…"],
  ["cancel_pending_action", "正在取消…"],
  ["generate_image", "正在画图…"],
  ["show_last_image", "正在找上一张图…"],
  ["set_reminder", "正在设置提醒…"],
  ["list_reminders", "正在查看提醒…"],
  ["cancel_reminder", "正在取消提醒…"],
]);

export type ToolNotice = { text: string; status: "running" | "completed" | "error" };

export function toolFeedback(event: Record<string, unknown>): ToolNotice | null {
  const { tool_name, status, ui_message } = event;
  if (typeof tool_name !== "string") return null;
  const label = typeof event.tool_label === "string" ? event.tool_label.trim().slice(0, 32) : "";
  const waiting = pending.get(tool_name) || (label && label + "…");
  if (!waiting) return null;
  if (status === "running") return { text: waiting, status };
  if (status !== "completed" && status !== "error") return null;
  // A completed call can still be waiting for confirmation. Never infer success
  // or display raw tool arguments, text content, local paths or model prompts.
  const text = typeof ui_message === "string" ? ui_message.trim().slice(0, 160) : "";
  if (text) return { text, status };
  return status === "error" ? { text: "操作未完成，请稍后重试。", status } : null;
}
