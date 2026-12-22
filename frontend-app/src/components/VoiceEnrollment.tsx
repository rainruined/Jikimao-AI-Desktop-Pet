import { useEffect, useRef, useState } from "react";
import { Mic, RotateCcw } from "lucide-react";
import { t } from "../i18n";
import { voiceSentences } from "../locales/welcome";
import { resolveBackendUrl } from "../services/config";
import { localVoiceEndpoint, voiceInput } from "../services/voiceInput";
import {
  beginEnrollment, cancelEnrollment, checkEnrollment, enrollmentProgress, saveEnrollment,
  validEnrollment, type EnrollmentInfo, type EnrollmentProgress,
} from "../services/voiceEnrollment";

type Session = { token?: string; saving?: boolean };

function discard(url: string, session: Session) {
  if (session.token && !session.saving) {
    void cancelEnrollment(url, session.token).catch(() => {});
    session.token = undefined;
  }
}

export function VoiceEnrollment({ base, disabled, onActive, onVoiceSetup, micOn, onRegistration }: {
  base: string; disabled: boolean; onActive: (active: boolean) => void; onVoiceSetup?: () => void; micOn?: boolean;
  onRegistration?: (registered: boolean | undefined) => void;
}) {
  const url = resolveBackendUrl(base, "/api/jkm/voice/enrollment");
  const local = localVoiceEndpoint(url);
  const current = useRef<Session>();
  const [info, setInfo] = useState<EnrollmentInfo>();
  const [progress, setProgress] = useState<EnrollmentProgress>();
  const [unavailable, setUnavailable] = useState(false);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const [revision, setRevision] = useState(0);
  const registration = !disabled && local && info?.available ? info.registered : undefined;

  useEffect(() => {
    onRegistration?.(registration);
    return () => onRegistration?.(undefined);
  }, [registration, onRegistration]);

  useEffect(() => {
    // Re-read on reconnect, without disturbing an in-progress browser recording.
    if (current.current) return;
    setUnavailable(false);
    setInfo(undefined);
    if (!local || disabled) return;
    const controller = new AbortController();
    let stopped = false;
    void checkEnrollment(url, controller).then(data => {
      if (!validEnrollment(data)) throw new Error();
      if (!stopped) setInfo(data);
    }).catch(() => { if (!stopped) setUnavailable(true); });
    return () => { stopped = true; controller.abort(); };
  }, [url, local, disabled, revision]);

  useEffect(() => () => {
    const session = current.current;
    current.current = undefined;
    if (session) {
      voiceInput.release();
      discard(url, session);
      onActive(false);
    }
  }, [url]);

  function finish(message: string) {
    const session = current.current;
    current.current = undefined;
    voiceInput.release();
    onActive(false);
    if (session) discard(url, session);
    setPending(false);
    setProgress(undefined);
    setNotice(message);
    setRevision((n) => n + 1);
  }

  async function start() {
    if (!info || current.current) return;
    if (!voiceInput.hold()) {
      setNotice("请先连接桌宠，并在悬浮条打开麦克风。");
      return;
    }
    const session: Session = {};
    current.current = session;
    onActive(true);
    setPending(true);
    setNotice("");
    try {
      session.token = await beginEnrollment(url, info.registered);
      if (current.current !== session) return discard(url, session);
      if (!voiceInput.ready()) return finish("麦克风或连接已关闭，已取消登记。");
      voiceInput.arm(session.token);
      setPending(false);
      setProgress({ phase: "recording", count: 0, hint: "" });
    } catch {
      if (current.current === session) finish("无法开始，请检查本机模型、连接或其他窗口的登记状态。");
    }
  }

  useEffect(() => {
    const session = current.current;
    if (!session?.token || !progress || pending || !info) return;
    const token = session.token;
    let stopped = false;
    let timer: number;
    const poll = async () => {
      if (stopped || session !== current.current || session.saving) return;
      if (!voiceInput.ready()) return finish("麦克风或连接已关闭，已取消登记。");
      try {
        const data = await enrollmentProgress(url, token, info.required);
        if (stopped || session !== current.current || session.saving) return;
        if (data.phase === "failed") return finish("未能提取一致的声纹。请关掉外放，在安静环境重试。");
        if (data.phase === "ready") voiceInput.arm(); // Hold ordinary chat without forwarding further audio.
        setProgress(data);
        timer = window.setTimeout(poll, 650);
      } catch {
        if (!stopped && session === current.current && !session.saving) finish("登记超时或连接中断，请重新开始。");
      }
    };
    timer = window.setTimeout(poll, 450);
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [url, Boolean(progress), pending]);

  async function commit() {
    const session = current.current;
    if (!session?.token || session.saving || progress?.phase !== "ready") return;
    if (!voiceInput.ready()) return finish("麦克风或连接已关闭，已取消登记。");
    session.saving = true;
    setPending(true);
    try {
      await saveEnrollment(url, session.token);
      if (current.current === session) {
        voiceInput.saved();
        finish("声纹已在本机更新，下一句话开始使用。");
      }
    } catch {
      session.saving = false;
      if (current.current === session) finish("未收到保存确认，请检查登记状态和本机连接。");
      else discard(url, session);
    }
  }

  const retry = <button type="button" data-voiceprint-retry className="ghost-btn" disabled={disabled}
    onClick={() => setRevision(n => n + 1)}><RotateCcw size={14} aria-hidden/>{t("重新检查")}</button>;
  if (!local || !info) return (
    <section className="panel-card voice-settings" data-voiceprint>
      <div className="card-label">{t("本人声纹")}</div>
      <fieldset>
        <p role="status">{t(!local ? "声纹登记只能在这台电脑上进行。请连接本机服务后重试。" : disabled ? "正在连接…"
          : unavailable ? "暂时连不上本机语音服务。请稍等几秒再试。" : "正在检查本机声纹…")}</p>
        {unavailable && local && retry}
      </fieldset>
    </section>
  );
  const action = info.registered ? "重新录制声纹" : "登记声纹";
  return (
    <section className="panel-card voice-settings" data-voiceprint data-registered={info.registered}>
      <div className="card-label">{t("本人声纹")}<span>{t(info.registered ? "已登记" : "未登记")}</span></div>
      <fieldset>
        {!info.available ? <><p>{t("本机声纹模型不可用，请检查安装。")}</p>{retry}</> : progress ? <>
          <progress aria-label={t("声纹录制进度")} style={{ width: "100%", accentColor: "var(--accent)" }} value={progress.count} max={info.required} />
          <p role="status">{t("已录 {0} / {1} 句", progress.count, info.required)}{" · "}
            {progress.phase === "ready" ? t("录制完成，可以保存或取消。") :
              progress.hint === "short" ? t("这句有点短。放慢一点，再读一次吧。") :
              progress.hint === "unclear" ? t("这句没听清。请靠近麦克风，再读一次。") :
              t("请自然说话，每句至少 {0} 秒，句间稍作停顿。", info.minimum_seconds)}
            {progress.phase === "recording" && <strong className="vs-practice">{t(voiceSentences[progress.count % voiceSentences.length])}</strong>}
          </p>
          <p>{t("登记时暂停本窗口的麦克风对话。关闭面板或切换页面会取消尚未保存的登记。")}</p>
        </> : onVoiceSetup ? <>
          <p>{t(info.registered ? "保存成功后才会替换现有声纹。" : "登记片段在本机处理，不保存原声，也不发送给聊天或语音服务。")}</p>
          <p data-voiceprint-mic={micOn ? "on" : "off"}>{t(micOn
            ? "进入向导会暂停语音聊天。录完或取消后，麦克风保持关闭。"
            : "点「开始录制」才会开麦，录完或取消后会自动关麦。")}</p>
        </> : <>
          <p>{t("声纹可选。请先关闭外放，打开麦克风，自然说 {0} 句，每句至少 {1} 秒。", info.required, info.minimum_seconds)}{" "}
            {t("登记片段在本机处理，不保存原声，也不发送给聊天或语音服务。")}</p>
          <p>{t("请在 {0} 分钟内完成并保存。", info.expires_seconds / 60)} {info.registered && t("保存成功后才会替换现有声纹。")}</p>
        </>}
        {info.available && <div className="btn-row">
          {!progress && <button type="button" data-voiceprint-open className="primary-btn" disabled={disabled || pending}
            onClick={() => onVoiceSetup ? onVoiceSetup() : void start()}>
            <Mic size={14} aria-hidden/>{t(pending ? "准备中…" : action)}
          </button>}
          {progress?.phase === "ready" && <button type="button" data-voiceprint-save className="primary-btn" disabled={pending}
            onClick={() => void commit()}>{t(pending ? "保存中…" : info.registered ? "保存并替换声纹" : "保存声纹")}</button>}
          {(progress || pending) && <button type="button" data-voiceprint-cancel className="ghost-btn"
            disabled={Boolean(progress && pending)} onClick={() => finish("已取消，声纹未更改。")}>{t("取消")}</button>}
        </div>}
        {notice && <p role="status">{t(notice)}</p>}
      </fieldset>
    </section>
  );
}
