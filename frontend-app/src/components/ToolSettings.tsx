import { t } from "../i18n";
import { useEffect, useState } from "react";
import { ChevronRight, Save } from "lucide-react";

const groups = [
  ["research", "联网查询和网页阅读", "可查公开资料、指定网页、作品角色和观众评价。查梗需要支持搜索的 Gemini。请说出具体的梗，搜索时只提交关键词。陪看时自动辨认角色需另行开启。"],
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

export function ToolSettings({ base }: { base: string }) {
  const url = base.replace(/\/+$/, "") + "/api/jkm/tool-permissions";
  const [values, setValues] = useState<Preferences>();
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal }).then(async res => {
      if (!res.ok) throw Error();
      const data = await res.json();
      if (!controller.signal.aborted) setValues(data);
    }).catch(() => {
      if (!controller.signal.aborted) setStatus("工具设置暂时不可用，请检查本机服务。");
    });
    return () => controller.abort();
  }, [url]);

  async function save() {
    setSaving(true);
    try {
      const res = await fetch(url, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(values),
      });
      if (!res.ok) throw Error();
      setValues(await res.json());
      setStatus("已保存，下一轮对话起生效。");
    } catch {
      setStatus("未保存，请检查本机服务。");
    } finally {
      setSaving(false);
    }
  }

  return <details className="panel-card bg-settings">
    <summary className="card-label"><ChevronRight size={14} /> {t("联网与桌面工具")}</summary>
    {values && <fieldset disabled={saving}>
      <p>{t("已开启的工具按你的要求直接执行。第一次打开陌生网站时会征求同意，以后访问同一站点直接打开。")}</p>
      {groups.map(([key, label, ...details]) => <div key={key}>
        <label className="toggle-row">
          <span>{t(label)}</span>
          <input type="checkbox" aria-describedby={"tool-detail-" + key} checked={values[key]} onChange={event => {
            setValues({ ...values, [key]: event.target.checked });
            setStatus("有未保存的更改。");
          }} />
        </label>
        <div id={"tool-detail-" + key}>{details.map(detail => <p key={detail}>{t(detail)}</p>)}</div>
      </div>)}
      <button type="button" className="primary-btn" onClick={save}><Save size={13} />{t("保存工具权限")}</button>
    </fieldset>}
    {status && <p role="status">{t(status)}</p>}
  </details>;
}
