import { roleDisplayName, t } from "../i18n";
import { useEffect, useState } from "react";
import { Save } from "lucide-react";

const groups = [
  ["research", "联网查询和网页阅读",
    "可查公开资料、作品角色和观众评价，也能读指定网页。查梗时请说出具体的梗名。",
    "联网搜索可用 Grok 4.7（xAI 直连）或支持搜索的 Gemini。搜索时只提交公开关键词，可能另行计费。",
    "后台陪看和自动辨认角色需要另行开启。"],
  ["media", "媒体播放和音量", "按你的口头或文字指令控制系统媒体键。"],
  ["windows", "管理窗口、浏览器标签页和应用",
    "可查程序名。点名后可请求关闭一个普通应用窗口，包括后台或已最小化的窗口。多个窗口请指定序号或说「当前窗口」。桌宠在前台时，请改用应用名和序号。强制退出仅限部分前台应用，可能丢失未保存的内容。",
    "浏览器在后台也能按标题或序号切换、关闭窗口或标签页。只剩一个标签页时，需明确要求关闭窗口。在 B 站、YouTube 和 niconico 可按画面顺序选择可见的视频。"],
  ["clipboard", "读取剪贴板文字", "按要求把剪贴板文字交给当前模型，请留意隐私。"],
  ["keyboard", "文字输入和快捷键", "请先打开目标窗口或聊天。她会核对前台窗口，按原样输入你这次指定的一行字。只有你在同一条指令里明确要求发送，才会发出去。"],
  ["mouse", "鼠标和屏幕坐标", "查询光标位置、移动、滚动或点击你指定的坐标。"],
  ["vision", "看图定位并点击", "将前台窗口可见内容交给 Gemini 定位，核对画面后点击。"],
] as const;
type Preferences = Record<(typeof groups)[number][0], boolean>;
type ToolPanel = Preferences & { role_id: string; role_name: string };
type Props = { base: string; expectedRoleId?: string; onRoleChanged?: () => void };
const changed = "角色已切换，已停止读写。请核对当前角色后刷新。";

function withRole(url: string, roleId?: string) {
  return roleId ? url + "?role_id=" + encodeURIComponent(roleId) : url;
}

async function readPanel(response: Response, roleId?: string): Promise<ToolPanel> {
  if (response.status === 409) throw new Error(changed);
  if (!response.ok) throw new Error();
  const data: ToolPanel = await response.json();
  if (!data?.role_id || typeof data.role_id !== "string" || typeof data.role_name !== "string"
    || groups.some(([key]) => typeof data[key] !== "boolean")) throw new Error();
  if (roleId && data.role_id !== roleId) throw new Error(changed);
  return data;
}

export function ToolSettings({ base, expectedRoleId, onRoleChanged }: Props) {
  const url = base.replace(/\/+$/, "") + "/api/jkm/tool-permissions";
  const [values, setValues] = useState<ToolPanel>();
  const [saved, setSaved] = useState<ToolPanel>();
  const [signal, setSignal] = useState<AbortSignal>();
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setSignal(controller.signal);
    setValues(undefined);
    setSaving(false);
    setStatus("");
    if (expectedRoleId === "") return () => controller.abort();
    fetch(withRole(url, expectedRoleId), { signal: controller.signal, cache: "no-store" }).then(async res => {
      const data = await readPanel(res, expectedRoleId);
      if (!controller.signal.aborted) { setValues(data); setSaved(data); }
    }).catch(error => {
      if (!controller.signal.aborted) setStatus(error?.message === changed ? changed : "工具设置暂时不可用，请检查本机服务。");
    });
    return () => controller.abort();
  }, [url, expectedRoleId]);

  async function save() {
    if (!values || !signal || signal.aborted || saving || (expectedRoleId !== undefined && values.role_id !== expectedRoleId)) return;
    setSaving(true);
    try {
      const permissions = Object.fromEntries(groups.map(([key]) => [key, values[key]]));
      const res = await fetch(withRole(url, values.role_id), {
        method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(permissions),
      });
      const data = await readPanel(res, values.role_id);
      if (signal.aborted) return;
      setValues(data);
      setSaved(data);
      setStatus("已保存，下一轮对话起生效。");
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof Error && error.message === changed) {
        setValues(undefined);
        setStatus(changed);
        onRoleChanged?.();
      } else setStatus("未保存，请检查本机服务。");
    } finally {
      if (!signal.aborted) setSaving(false);
    }
  }

  return <section className="panel-card bg-settings permissions" aria-label={t("联网与桌面工具")} data-writing={saving}
    data-unsaved={!!values && groups.some(([key]) => values[key] !== saved?.[key])}>
    {values && (expectedRoleId === undefined || expectedRoleId === values.role_id) && <fieldset disabled={saving} data-tool-role={values.role_id}>
      <p><strong>{t("工具权限仅对 {0} 生效。", roleDisplayName(values.role_id, values.role_name))}</strong> {t("已开启的工具按你的要求直接执行。第一次打开陌生网站时会征求同意，以后访问同一站点直接打开。")}</p>
      {groups.map(([key, label, ...details]) => <div key={key}>
        <label className="toggle-row">
          <span>{t(label)}</span>
          <input type="checkbox" aria-describedby={"tool-detail-" + key} checked={values[key]} onChange={event => {
            const updated = { ...values, [key]: event.target.checked };
            setValues(updated);
            setStatus(groups.some(([name]) => updated[name] !== saved?.[name]) ? "有未保存的更改。" : "");
          }} />
        </label>
        <div id={"tool-detail-" + key}>{details.map(detail => <p key={detail}>{t(detail)}</p>)}</div>
      </div>)}
      <footer className="form-commit">
        {status && <p role="status">{t(status)}</p>}
        <button type="button" className="primary-btn" disabled={!groups.some(([name]) => values[name] !== saved?.[name])}
          onClick={save}><Save size={15} />{t("保存工具权限")}</button>
      </footer>
    </fieldset>}
    {!values && status && <p role="status">{t(status)}</p>}
  </section>;
}
