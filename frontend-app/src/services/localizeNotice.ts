import { language, t } from "../i18n";

// Match complete server templates only. The captured strings are display values,
// never keys, and should survive punctuation and placeholder-like text verbatim.
const templates: [RegExp, string][] = [
  [/^已设好提醒，将在 ((?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d) 提醒你。$/, "已设好提醒，将在 {0} 提醒你。"],
  [/^已取消 (\d+) 条提醒。$/, "已取消 {0} 条提醒。"],
  [/^生图请求失败（HTTP (\d{3})），请检查所选模型与接口。$/, "生图请求失败（HTTP {0}），请检查所选模型与接口。"],
  [/^鼠标已移动到 \((-?\d+), (-?\d+)\)。$/, "鼠标已移动到 ({0}, {1})。"],
  [/^已在 \((-?\d+), (-?\d+)\) 点击 (\d+) 次。$/, "已在 ({0}, {1}) 点击 {2} 次。"],
  [/^已向上滚动 (\d+) 格。$/, "已向上滚动 {0} 格。"],
  [/^已向下滚动 (\d+) 格。$/, "已向下滚动 {0} 格。"],
  [/^主屏幕 (\d+)×(\d+)，鼠标像素坐标 \((-?\d+), (-?\d+)\)，归一化 \((\d+), (\d+)\)。$/,
    "主屏幕 {0}×{1}，鼠标像素坐标 ({2}, {3})，归一化 ({4}, {5})。"],
  [/^主屏幕 (\d+)×(\d+)，鼠标像素坐标 \((-?\d+), (-?\d+)\)，不在主屏内。$/,
    "主屏幕 {0}×{1}，鼠标像素坐标 ({2}, {3})，不在主屏内。"],
  [/^已发送媒体键 (play_pause|next|prev|volume_up|volume_down|mute)，共 (\d+) 次。$/, "已发送媒体键 {0}，共 {1} 次。"],
  [/^已请求快进 (\d+) 秒。$/, "已请求快进 {0} 秒。"],
  [/^已请求快退 (\d+) 秒。$/, "已请求快退 {0} 秒。"],
  [/^已请求跳转到 (\d+) 秒。$/, "已请求跳转到 {0} 秒。"],
];

const openResults: [RegExp, string][] = [
  [/^已打开(.+)。本次未能保存站点偏好。$/, "已打开{0}。本次未能保存站点偏好。"],
  [/^已打开(.+)。$/, "已打开{0}。"],
  [/^已请求启动(.+)。$/, "已请求启动{0}。"],
  [/^无法打开(.+)，请检查本机应用。$/, "无法打开{0}，请检查本机应用。"],
];

function targetLabel(label: string) {
  const app = /^应用「([^「」\r\n]+)」$/.exec(label);
  if (app) return t("应用「{0}」", app[1]);
  const site = /^网站 ([a-zA-Z0-9.:[\]-]+)$/.exec(label);
  if (site) return t("网站 {0}", site[1]);
  const candidate = /^「([^「」\r\n]+)」的候选官网 ([a-zA-Z0-9.:[\]-]+)$/.exec(label);
  if (candidate) return t("「{0}」的候选官网 {1}", candidate[1], candidate[2]);
  const search = /^ ([a-zA-Z0-9.:[\]-]+) 的搜索结果$/.exec(label);
  if (search) return t("{0} 的搜索结果", search[1]);
}

/** Localize an existing ToolNotice.text only. Never inspect tool arguments or results. */
export function localizeNotice(text: string): string {
  // Older backends included a countdown and fixed reply words. Keep only the verified target.
  const question = /^(?:要打开 ?(.+) 吗？|是否打开(.+)？请在 \d+ 秒内回复「确认」或「取消」。|(?:正在等待|等待你下一句话)确认是否打开(.+)。)$/.exec(text);
  if (question) {
    const target = question[1] || question[2] || question[3];
    const host = /^(?:网站 )?([a-zA-Z0-9.:[\]-]+)$/.exec(target);
    if (host) return t("要打开 {0} 吗？", host[1]);
    const site = /^「([^「」\r\n]+)」的(?:候选)?官网 ([a-zA-Z0-9.:[\]-]+)$/.exec(target);
    if (site) return t("要打开「{0}」的官网 {1} 吗？", site[1], site[2]);
  }
  const translated = t(text);
  if (translated !== text || language() === "zh") return translated;
  for (const [pattern, key] of templates) {
    const match = pattern.exec(text);
    if (match) return t(key, ...match.slice(1));
  }
  for (const [pattern, key] of openResults) {
    const match = pattern.exec(text);
    if (!match) continue;
    const target = targetLabel(match[1]);
    if (target) return t(key, target);
  }
  return text;
}
