import React, { useSyncExternalStore } from "react";
import { t } from "../i18n";
import { canFrame, getFraming, setFraming, subscribeFraming } from "../services/framing";
import type { Live2DModelInfo } from "../types/pet";
import { hasCore } from "./orbit/orbit";

export function useFraming(model?: Live2DModelInfo | null) {
  return useSyncExternalStore(subscribeFraming, () => model ? getFraming(model) : "full");
}

export function FramingPicker({ model, compact = false, disabled }: {
  model?: Live2DModelInfo | null;
  compact?: boolean;
  disabled?: boolean;
}) {
  const frame = useFraming(model);
  if (!canFrame(model) || !hasCore()) return null;
  const label = t("桌面取景");
  const hint = t("每套立绘单独记住取景，桌面和预览同步更新。");
  return <div className={compact ? "cs-framing" : "panel-card framing-card"} role="group" aria-label={label} title={hint}>
    {!compact && <div className="card-label">{label}</div>}
    <div className={compact ? "segments" : "outfit-choices"}>
      {(["full", "half"] as const).map(mode =>
        <button key={mode} type="button" data-frame={mode} className={compact ? undefined : "frame-choice"}
          disabled={disabled} aria-pressed={frame === mode} onClick={() => setFraming(model, mode)}>
          {t(mode === "full" ? "全身" : "半身")}
        </button>)}
    </div>
    {!compact && <div className="skin-desc">{hint}</div>}
  </div>;
}
