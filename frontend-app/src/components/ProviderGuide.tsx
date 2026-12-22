import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { t } from "../i18n";

const sites = {gemini: "Google AI Studio", grok: "xAI Console", deepseek: "DeepSeek Platform"};

// The native side owns all destinations. A custom base URL never becomes a link.
export function ProviderGuide({ kind, watching, disabled }: {kind: string; watching?: boolean; disabled?: boolean}) {
  const [failed, setFailed] = useState(false);
  if (kind !== "gemini" && kind !== "grok" && kind !== "deepseek") return null;
  const portal = sites[kind];
  if (watching) return <small className="key-guide" role="status">{t("管理密钥前，请先结束屏幕共享。")}</small>;
  const open = window.petApi?.openKeyPage;
  if (!open || failed) return <small className="key-guide" role="status">{t("可在 {0} 的 API Keys 页面创建密钥。", portal)}</small>;
  return <button type="button" data-key-page={kind} className="key-guide" disabled={disabled}
    title={t("在浏览器打开 {0}", portal)} onClick={event => {
      if (event.isTrusted) void open(kind).then(ok => setFailed(!ok)).catch(() => setFailed(true));
    }}><ExternalLink size={14}/>{t("去 {0} 获取密钥", portal)}</button>;
}
