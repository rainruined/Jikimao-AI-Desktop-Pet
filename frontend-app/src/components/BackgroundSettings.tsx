import React, { useCallback, useLayoutEffect, useRef, useState } from "react";
import { ChevronRight, RefreshCw, Save } from "lucide-react";
import { language, t } from "../i18n";
import { RoleChanged } from "../services/api";
import { resolveBackendUrl } from "../services/config";
import {
  backgroundStatus, watchStatus, duration, effortTitle, foreground, frontIds, modelFeatures, roleUrl, settingsPayload, taskIds, tasks, taskTitle,
  type Metrics, type Route, type Snapshot,
} from "../services/modelSettings";

async function request(url: string, options: RequestInit, roleId?: string): Promise<Snapshot> {
  const response = await fetch(roleUrl(url, roleId), { cache: "no-store", ...options });
  if (response.status === 409) throw new RoleChanged();
  if (!response.ok) throw new Error("Background settings unavailable");
  const data: Snapshot = await response.json();
  if ((roleId || options.method === "POST") && (data.role_id ?? "") !== (roleId ?? "")) throw new RoleChanged();
  if (data.role_id != null && typeof data.role_id !== "string") throw new Error("Invalid role");
  if (!data.total || taskIds.some((id) => !data.tasks?.[id])) throw new Error("Incomplete settings");
  if (data.foreground && frontIds.some((id) => !data.foreground?.[id])) throw new Error("Incomplete routes");
  return data;
}

function Effort({ id, route }: { id: string; route: Partial<Route> }) {
  const preference = route.effort_override || "auto";
  const current = route.model ? t(effortTitle(route.effort || "")) : t("未启用");
  const choices = route.effort_choices ?? [];
  const inactive = preference !== "auto" && !choices.includes(preference);
  const locked = route.effort_locked || (!choices.length && !inactive);
  return (
    <div className="bg-effort">
      {locked ? (
        <span>{route.effort_locked ? t("{0} · 启动指定", current) : current}</span>
      ) : (
        <select className="select-input" name={id + "-effort"} aria-label={t("{0}推理强度", t(taskTitle(id)))}
          defaultValue={preference}>
          <option value="auto">{preference === "auto" ? t("自动 · {0}", current) : t("自动")}</option>
          {inactive && <option value={preference} disabled>{t("{0}（保留）", t(effortTitle(preference)))}</option>}
          {choices.map((level) => <option key={level} value={level}>{t(effortTitle(level))}</option>)}
        </select>
      )}
      {inactive && !locked && <small title={t("已保存档位当前不适用，可选择自动以重置")}>{t("暂用 · {0}", current)}</small>}
    </div>
  );
}

function Performance({ base, roleId, onRoleChanged }: { base: string; roleId?: string; onRoleChanged: () => void }) {
  const url = roleUrl(resolveBackendUrl(base, "/api/jkm/performance"), roleId);
  const [open, setOpen] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [metrics, setMetrics] = useState<Metrics>();
  const [error, setError] = useState(false);
  const [loading, setLoading] = useState(false);

  useLayoutEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true);
    setMetrics(undefined);
    setError(false);
    void fetch(url, { signal: controller.signal, cache: "no-store" }).then(async (response) => {
      if (response.status === 409) throw new RoleChanged();
      if (!response.ok) throw new Error();
      const data: Metrics = await response.json();
      if ((data.role_id ?? "") !== (roleId ?? "")) throw new RoleChanged();
      if (!Array.isArray(data.rows) || !Number.isInteger(data.window)) throw new Error();
      if (!controller.signal.aborted) setMetrics({ ...data, rows: data.rows.filter((row) => row.calls > 0) });
    }).catch((error) => {
      if (controller.signal.aborted) return;
      if (error instanceof RoleChanged) onRoleChanged();
      else setError(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [url, open, refresh, roleId, onRoleChanged]);

  return (
    <details className="bg-fold" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="card-label"><ChevronRight size={13} /> {t("响应耗时")}</summary>
      <div className="bg-metrics" aria-busy={loading}>
        <div className="bg-refresh">
          <p>{error ? t("暂时无法读取耗时。") : metrics ? t("本次运行 · 每项最近 {0} 次", metrics.window) : t("正在读取…")}</p>
          <button type="button" className="ghost-btn" disabled={loading} onClick={() => setRefresh((n) => n + 1)}>
            <RefreshCw size={12} />{loading ? t("读取中") : t("刷新")}
          </button>
        </div>
        {!error && metrics && (metrics.rows.length ? <>
          {Array.isArray(metrics.audio) && metrics.audio.length > 0 && <section className="bg-metric">
            <strong>{t("首包语音")}</strong>
            <p>{t("从后端收到输入到发出首段音频的中位数，含工具前的短回应，不含设备播放。")}</p>
            {metrics.audio.map((item) => <div key={item.task}>
              <span>{t("{0} · {1} 次", item.task === "voice" ? t("语音输入") : t(taskTitle(item.task)), item.calls)}</span>
              <b>{duration(item.first_audio_ms)}</b>
            </div>)}
          </section>}
          <p>{t("以下按最近使用的模型和强度统计成功请求的中位数。首段指首段文字或工具调用。仅显示服务返回的 token 数，不代表账单。")}</p>
          {metrics.rows.map((row) => (
            <section className="bg-metric" key={row.task}>
              <div><strong>{t(taskTitle(row.task))}</strong><span>{t("成功 {0}/{1} · 重试 {2} 次", row.successes, row.calls, row.retries)}</span></div>
              <p>
                <b>{row.model === "自定义模型" ? t("自定义模型") : row.model || t("未知模型")}</b>
                {row.task !== "image" && " · " + (row.effort === "none" ? t("无思考") : t(effortTitle(row.effort)))}
              </p>
              <div><span>{t("首段")} <b>{duration(row.first_ms)}</b></span><span>{t("完成")} <b>{duration(row.total_ms)}</b></span></div>
              {row.total_tokens != null && <p>
                {row.prompt_tokens != null && t("输入 {0}", row.prompt_tokens.toLocaleString(language())) + " · "}
                {t("总计 {0} token", row.total_tokens.toLocaleString(language()))}
                {row.reported ? t("（{0} 次有数据）", row.reported) : ""}
              </p>}
            </section>
          ))}
        </> : <p>{t("还没有已结束的请求。聊几句后刷新看看。")}</p>)}
      </div>
    </details>
  );
}

interface BackgroundProps {
  base: string;
  refresh: number;
  // Undefined permits legacy, unscoped service calls. An empty ID is a
  // window still waiting for its own role handshake.
  expectedRoleId?: string;
  onRoleChanged: () => void;
}

export function BackgroundSettings({ base, refresh, expectedRoleId, onRoleChanged }: BackgroundProps) {
  const url = resolveBackendUrl(base, "/api/jkm/background");
  const [loaded, setSnapshot] = useState<Snapshot>();
  const snapshot = expectedRoleId === undefined || (expectedRoleId && expectedRoleId === loaded?.role_id) ? loaded : undefined;
  const [revision, setRevision] = useState(0);
  const [retry, setRetry] = useState(0);
  const [notice, setNotice] = useState<string | typeof taskIds>("");
  const [saving, setSaving] = useState(false);
  const [quickPending, setQuickPending] = useState(false);
  const [dirty, setDirty] = useState(false);
  const lifetime = useRef<AbortController>();
  const conflict = "角色已切换，已停止读写。请核对当前角色后刷新。";
  const stopForConflict = useCallback(() => {
    if (lifetime.current?.signal.aborted) return;
    lifetime.current?.abort();
    setSnapshot(undefined);
    setSaving(false);
    setNotice(conflict);
    onRoleChanged();
  }, [onRoleChanged]);

  useLayoutEffect(() => {
    const controller = new AbortController();
    lifetime.current = controller;
    setSnapshot(undefined);
    setQuickPending(false);
    setDirty(false);
    setNotice("");
    setSaving(false);
    if (expectedRoleId !== "") {
      void request(url, { signal: controller.signal }, expectedRoleId).then((data) => {
        if (!controller.signal.aborted) setSnapshot(data);
      }).catch((error) => {
        // Do not remount on a read conflict: a different window may still
        // own the service and a remount would restart the same rejected GET.
        if (!controller.signal.aborted) setNotice(error instanceof RoleChanged
          ? conflict : "读取失败，请检查后端版本和连接后刷新。");
      });
    }
    return () => controller.abort();
  }, [url, refresh, retry, expectedRoleId]);

  // Bind each rendered form to the lifetime of its own read. An old submit
  // handler must never adopt a newer role's live controller.
  const signal = lifetime.current?.signal;
  const save = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!snapshot || saving || !signal || signal.aborted) return;
    const payload = settingsPayload(snapshot, new FormData(event.currentTarget));
    setSaving(true);
    setNotice("");
    try {
      const data = await request(url, {
        method: "POST", signal,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }, expectedRoleId ?? snapshot.role_id);
      if (signal.aborted) return;
      setSnapshot(data);
      setQuickPending(false);
      setDirty(false);
      setRevision((n) => n + 1);
      const ignored = taskIds.filter((id) => !data.tasks[id].model_locked && payload.tasks[id].model
        && payload.tasks[id].model !== data.tasks[id].override);
      setNotice(ignored.length ? ignored : "已保存，后续请求将使用新设置。");
    } catch (error) {
      if (signal.aborted) return;
      if (error instanceof RoleChanged) stopForConflict();
      else setNotice("保存失败，请检查模型名称、次数上限和后端连接。");
    } finally {
      if (!signal.aborted) setSaving(false);
    }
  };

  const onChange = (event: React.FormEvent<HTMLFormElement>) => {
    setNotice("");
    setDirty(Array.from(event.currentTarget.elements).some(input => {
      // The console may be drawn in another window, where instanceof is never true.
      if (input.tagName === "SELECT") return Array.from((input as HTMLSelectElement).options).some(o => o.defaultSelected !== o.selected);
      if (input.tagName !== "INPUT") return false;
      const { type, checked, defaultChecked, value, defaultValue } = input as HTMLInputElement;
      return type === "checkbox" ? checked !== defaultChecked : value !== defaultValue;
    }));
    const name = (event.target as HTMLInputElement).name;
    if (!snapshot || !modelFeatures(snapshot).quick || !["quick_reply", "profile", "chat-effort"].includes(name)) return;
    const next = settingsPayload(snapshot, new FormData(event.currentTarget));
    setQuickPending(next.quick_reply !== snapshot.quick_reply || next.profile !== snapshot.profile
      || next.efforts?.chat !== snapshot.foreground?.chat.effort_override);
  };

  const total = snapshot?.total;
  const features = snapshot && modelFeatures(snapshot);
  const front = snapshot?.foreground;
  const watch = snapshot?.tasks.watch;
  const lockedLabel = t("（由启动设置指定）");
  const showWatchLimit = (event: React.MouseEvent<HTMLButtonElement>) => {
    const target = event.currentTarget.form?.elements.namedItem("watch-limit") as HTMLInputElement | null | undefined;
    if (target?.tagName !== "INPUT") return;
    const group = target.closest("details");
    if (group) group.open = true;
    target.scrollIntoView({ block: "center" });
    target.focus({ preventScroll: true });
  };
  return (
    <details open className="panel-card bg-settings" data-background-role={snapshot?.role_id}
      data-writing={saving} data-unsaved={!!snapshot && dirty}>
      <summary className="card-label">
        <ChevronRight size={14} /> {t("陪伴、模型与用量")}
        <span>{total ? features?.background ? t("后台 {0} / {1} 次", total.used ?? "—", total.limit) : t("后台未启用")
          : notice ? t("暂不可用") : t("读取中…")}</span>
      </summary>
      {snapshot && features && <section className="bg-current">
        <div>{t("当前角色的主模型")} <strong>{features.model || t("未启用")}</strong></div>
        {snapshot.foreground_ready === false && <p>{t("对话接口尚未就绪，当前显示的是预设模型。请检查连接设置。")}</p>}
        {!features.background && <>
          <p>{features.proxy ? t("此角色使用 CLIProxy，后台任务未启用。")
            : t("此角色尚未授权后台任务，或后台接口暂不可用。请在连接设置的「更多选项」中查看授权。")}</p>
          <p>{t("保存这里的偏好不会开启后台任务。")}</p>
        </>}
        {features.background && snapshot.watch_reply_model && <p>{t("视频吐槽模型　{0}", snapshot.watch_reply_model)}</p>}
      </section>}
      {front && <Performance base={base} roleId={expectedRoleId ?? snapshot?.role_id} onRoleChanged={stopForConflict} />}
      {snapshot && features && (
        <form onSubmit={save} onChange={onChange}>
          <fieldset disabled={saving}>
            <div className="bg-fields" key={revision}>
              <label className="field-row">
                {t("视频陪看与偶尔偷看")}{snapshot.locked.initiative && lockedLabel}
                <select className="select-input" name="initiative" defaultValue={snapshot.initiative} disabled={snapshot.locked.initiative}>
                  <option value="quiet">{t("静默 · 只在我提问时回应")}</option>
                  <option value="low">{t("自然 · 约一分钟接一句")}</option>
                  <option value="active">{t("活跃 · 约半分钟到一分钟")}</option>
                </select>
              </label>
              <p>{t("看到有意思的新内容时，她才会接话。视频暂停、画面重复、播放片头片尾或你说话时，她会等一等。调整频率不会自动开启共享或偷看。")}</p>
              {watch && <section className="watch-usage" aria-label={t("本机视频陪看用量")}>
                <div>
                  <strong>{t("视频陪看用量")}</strong>
                  <span>{t("{0} / {1} 次", watch.used ?? "—", watch.limit)}</span>
                  {watch.limit_locked ? <small>{t("启动时指定")}</small> :
                    <button type="button" onClick={showWatchLimit}>{t("调整每日上限")}</button>}
                </div>
                <progress value={watch.used ?? 0} max={Math.max(watch.limit, 1)} aria-label={t("今日视频陪看请求次数")} />
                <p>{watchStatus(snapshot, t)} {t("本机按天计数，午夜重置。")}</p>
              </section>}
              {features.background && snapshot.local_model && <p>{t("陪看和对话使用同一个本机模型。自动联网查角色与制作资料已暂停。")}</p>}
              {features.chooseWatch && (
                <label className="field-row">
                  {t("视频陪看时的吐槽模型")}{snapshot.locked.watch_reply && lockedLabel}
                  <select className="select-input" name="watch_reply" defaultValue={snapshot.watch_reply} disabled={snapshot.locked.watch_reply}>
                    <option value="auto">{t("自动 · 跟随当前方案")}</option>
                    <option value="observe">{t("节省用量 · 跟随画面观察模型")}</option>
                    <option value="deep">{t("Gemini 直连优先 Helium")}</option>
                  </select>
                </label>
              )}
              {features.lookup && snapshot.watch_reply && <>
                <label className="bg-check">
                  <input type="checkbox" name="watch_facts" defaultChecked={snapshot.watch_facts} disabled={snapshot.locked.watch_facts} />
                  {t("吐槽时参考公开制作资料")}{snapshot.locked.watch_facts && lockedLabel}
                </label>
                <p>{t("只用确认过的片名查 Bangumi，了解制作团队和已登场角色的配音。截图、语音和聊天不会发给资料站。")}</p>
              </>}
              {snapshot.watch_parallels && <>
                <label className="field-row">
                  {t("跨作品联想")}{snapshot.locked.watch_parallels && lockedLabel}
                  <select className="select-input" name="watch_parallels"
                    defaultValue={snapshot.watch_parallels} disabled={snapshot.locked.watch_parallels}>
                    <option value="natural">{t("偶尔提起相似的角色")}</option>
                    <option value="asked">{t("只在我问像谁时提起")}</option>
                    <option value="off">{t("关闭联想")}</option>
                  </select>
                </label>
                <p>{t("她会从你们一起看过的作品里找相似的角色。静默时不主动提起，关闭联想也会保留观看记录。")}</p>
              </>}
              {features.lookup && <>
              <label className="bg-check">
                <input type="checkbox" name="auto_cast" defaultChecked={snapshot.auto_cast} disabled={snapshot.locked.auto_cast} />
                {t("允许一起看视频时联网辨认角色")}{snapshot.locked.auto_cast && lockedLabel}
              </label>
              <p>{t("可能将作品名、角色线索交给外部资料站或搜索服务，也可能查到剧透。默认关闭。")}</p>
              </>}
              <div className="bg-line">
                <label className="field-row">
                  {t("模型方案")}{snapshot.local_model ? t("（本机）") : snapshot.profile_locked && lockedLabel}
                  <select className="select-input" name="profile" defaultValue={snapshot.profile} disabled={snapshot.profile_locked}>
                    {features.gemini || features.proxy ? <>
                      <option value="low">{t("低消耗")}</option>
                      <option value="balanced">{t("均衡")}</option>
                      <option value="quality">{t("高质量")}</option>
                    </> : <option value={snapshot.profile === "single" ? "low" : snapshot.profile}>{t("按任务设置模型")}</option>}
                    <option value="single">{t("统一使用当前模型")}</option>
                  </select>
                </label>
                <label className="field-row">
                  {snapshot.total.limit_locked ? t("总上限 · 锁定") : t("后台总上限")}
                  <input name="limit" type="number" required min={0} max={100000} step={1}
                    disabled={snapshot.total.limit_locked} defaultValue={snapshot.total.limit} />
                </label>
              </div>
              <p>{snapshot.day} · {backgroundStatus(snapshot, t)}</p>
              {front && (features.gemini || frontIds.some(id => front[id].model !== features.model)) && <>
                {features.gemini && <div className="bg-route bg-columns"><span>{t("对话模型")}</span><span>{t("推理强度")}</span></div>}
                {frontIds.map((id) => (
                  <div className="bg-route" key={id}>
                    <div><strong>{t(foreground[id])}</strong><p>{front[id].model || t("未启用")}</p></div>
                    {features.gemini && <Effort id={id} route={front[id]} />}
                  </div>
                ))}
                {features.gemini && <p>{t("自动档跟随方案。推理越深通常越慢。切换模型或方案后，保存以刷新可选档位。")}</p>}
              </>}
              {features.quick && <>
                <label className="bg-check">
                  <input type="checkbox" name="quick_reply" defaultChecked={snapshot.quick_reply} disabled={snapshot.locked.quick_reply} />
                  {t("快速回应")}{snapshot.locked.quick_reply && lockedLabel}
                  {snapshot.quick_active !== undefined && (
                    <span className={!quickPending && snapshot.quick_active ? "quick-active" : ""}>
                      {quickPending ? t("待保存") : snapshot.quick_active ? t("已生效") : snapshot.quick_reply ? t("暂未生效") : t("已关闭")}
                    </span>
                  )}
                </label>
                <p>{t("纯文字的简短问候和单个常用指令可用 3.5 Flash-Lite · minimal。仅适用于 Gemini 直连、默认主模型和自动对话强度，单模型及高质量档停用。")}</p>
              </>}
            </div>
            <details className="bg-fold" open={!front || undefined}>
              <summary className="card-label"><ChevronRight size={13} /> {t("后台任务设置")} <span>{t("{0} 项", taskIds.length)}</span></summary>
              <div className="bg-fields" key={revision}>
                <p>{t("后台接口　{0}", snapshot.destination || t("未启用"))}</p>
                <p>{t("上限按每天请求次数计算，含失败和重试。填 0 可关闭任务，总上限填 0 可关闭全部后台请求。")}</p>
                <p>{t("模型按接口保存，留空时跟随方案，灰字为当前模型。单模型方案忽略各项模型名。后台接口停用时锁定模型，启动时指定的设置也会锁定。")}</p>
                {taskIds.map((id) => {
                  const task = snapshot.tasks[id];
                  return (
                    <div key={id} className="bg-task">
                      <div className="bg-line">
                        <label className="field-row">
                          <span>{t("{0} · 已用 {1} 次", task.model_locked ? t("{0} · 锁定", t(tasks[id])) : t(tasks[id]), task.used ?? "—")}</span>
                          <input name={id} defaultValue={task.model_locked ? task.model : task.override}
                            disabled={task.model_locked} placeholder={task.model || t("未启用")} maxLength={150}
                            title={task.model} aria-label={t("{0}模型", t(tasks[id]))} autoComplete="off" />
                        </label>
                        <label className="field-row">
                          {task.limit_locked ? t("上限 · 锁定") : t("每日上限")}
                          <input disabled={task.limit_locked} name={id + "-limit"} aria-label={t("{0}每日上限", t(tasks[id]))} type="number"
                            required min={0} max={100000} step={1} defaultValue={task.limit}
                            onInvalid={(e) => { const group = e.currentTarget.closest("details"); if (group) group.open = true; }} />
                        </label>
                      </div>
                      {id === "anime_summary" && <p>{t("整理一起看过的重要片段和当时的对话，方便以后回忆。随手刷到的短视频默认不记，想留住时可以说「记住这一幕」。")}</p>}
                      {!task.model_locked && task.override && task.override !== task.model && <p>{t("当前模型　{0}", task.model || t("未启用"))}</p>}
                      {front && features.geminiBackground && <div className="bg-route">
                        <span>{t("推理强度")}</span>
                        <Effort id={id} route={task} />
                      </div>}
                    </div>
                  );
                })}
              </div>
            </details>
            <button className="primary-btn" type="submit">
              <Save size={13} />{saving ? t("保存中…") : t("保存模型与陪伴设置")}
            </button>
          </fieldset>
        </form>
      )}
      {notice && <p role="status">{Array.isArray(notice)
        ? t("{0}未采用填写的模型，请核对接口和模型名。其他设置已保存。",
          new Intl.ListFormat(language()).format(notice.map((id) => t(tasks[id]))))
        : t(notice)}</p>}
      {notice && !snapshot && <button type="button" className="ghost-btn" onClick={() => setRetry(n => n + 1)}>
        <RefreshCw size={12} />{t("刷新")}
      </button>}
    </details>
  );
}
