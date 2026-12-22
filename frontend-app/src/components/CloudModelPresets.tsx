import { t } from "../i18n";
import { deepseekPresets, geminiPresets } from "../services/modelConnection";

type Props = {
  value: string;
  onPick: (model: string) => void;
  disabled?: boolean;
  wizard?: boolean;
  deepseek?: boolean;
};

export function CloudModelPresets({ value, onPick, disabled, wizard, deepseek = false }: Props) {
  const models = deepseek ? deepseekPresets : geminiPresets;
  return <div className={wizard ? "setup-presets" : "connection-presets"} role="group" aria-label={t("模型名称")}>
    {models.map(({ name, id }) => (
      <button key={id} type="button" data-gemini-model={deepseek ? undefined : id}
        data-deepseek-model={deepseek ? id : undefined} className={wizard ? undefined : "ghost-btn"}
        disabled={disabled} onClick={() => onPick(id)} aria-pressed={value.trim() === id}>{name}</button>
    ))}
    {!deepseek && value.trim() === "gemini-helium" && <small>
      {t("Helium 聊天默认用 minimal 低延迟档，仍可能进行少量推理。手动设置的推理强度优先。")}
    </small>}
  </div>;
}
