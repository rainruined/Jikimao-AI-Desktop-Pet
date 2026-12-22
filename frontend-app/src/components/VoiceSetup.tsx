import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, CircleAlert, CircleCheck, LoaderCircle, Mic, RotateCcw, ShieldCheck } from "lucide-react";
import { t } from "../i18n";
import { voiceSentences } from "../locales/welcome";
import { resolveBackendUrl } from "../services/config";
import { localVoiceEndpoint, voiceInput } from "../services/voiceInput";
import {
  beginEnrollment, cancelEnrollment, checkEnrollment, enrollmentProgress,
  saveEnrollment, validEnrollment, type EnrollmentInfo,
} from "../services/voiceEnrollment";
import "./VoiceSetup.css";

type Props = {
  base: string;
  startMic: () => Promise<string>;
  stopMic: () => void;
  onDone: (saved: boolean) => void;
  voiceOnly: boolean;
};
type State = "checking" | "intro" | "starting" | "recording" | "ready" | "saving" | "saved" | "error";
type Attempt = {
  url: string; stopMic?: () => void; held?: boolean; token?: string; saving?: boolean;
  timer?: number; expiry?: number;
};

function discard(attempt: Attempt) {
  if (!attempt.token || attempt.saving) return;
  const pending = cancelEnrollment(attempt.url, attempt.token).catch(() => {});
  attempt.token = undefined;
  return pending;
}

export function VoiceSetup({ base, startMic, stopMic, onDone, voiceOnly }: Props) {
  const url = resolveBackendUrl(base, "/api/jkm/voice/enrollment");
  const [state, setState] = useState<State>("checking");
  const [info, setInfo] = useState<EnrollmentInfo>();
  const [count, setCount] = useState(0);
  const [hint, setHint] = useState("");
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const current = useRef<Attempt>();
  const checking = useRef<AbortController>();
  const prompt = useRef<HTMLDivElement>(null);
  const done = useRef(onDone);
  done.current = onDone;

  function close() {
    const attempt = current.current;
    if (!attempt) return;
    current.current = undefined;
    window.clearTimeout(attempt.timer);
    window.clearTimeout(attempt.expiry);
    if (attempt.held) voiceInput.arm();
    attempt.stopMic?.();
    if (attempt.held) voiceInput.release();
    return discard(attempt);
  }

  function leave(saved: boolean) {
    checking.current?.abort();
    checking.current = undefined;
    close();
    done.current(saved);
  }

  function fail(message: string) {
    close();
    setError(message);
    setState("error");
  }

  useEffect(() => {
    // On a short screen, the Start button can be below the reading prompt.
    // Bring the next step into view without focusing the destructive action.
    if (state === "recording" || state === "ready" || state === "error" || state === "saved") {
      prompt.current?.scrollIntoView({ block: "nearest" });
    }
  }, [state]);

  useEffect(() => {
    const controller = new AbortController();
    checking.current = controller;
    setState("checking");
    setInfo(undefined);
    setCount(0);
    setHint("");
    setError("");
    const stop = () => {
      if (checking.current === controller) checking.current = undefined;
      controller.abort();
      close();
    };
    window.addEventListener("pagehide", stop);
    async function check() {
      if (!localVoiceEndpoint(url)) return fail("声纹登记只能在这台电脑上进行。请连接本机服务后重试。");
      try {
        const data = await checkEnrollment(url, controller);
        if (controller.signal.aborted) return;
        if (data.available === false) return fail("没有找到本机声纹模型。可以跳过，修复安装后再录制。");
        // First run never replaces an existing registration. Only a deliberate
        // trip to Settings offers a new recording and a separate Replace action.
        if (data.registered === true && !voiceOnly) return leave(true);
        if (!validEnrollment(data)) throw new Error();
        setInfo(data);
        setState("intro");
      } catch {
        if (checking.current === controller) fail("暂时连不上本机语音服务。请稍等几秒再试。");
      }
    }
    void check();
    return () => {
      window.removeEventListener("pagehide", stop);
      stop();
    };
  }, [url, revision, voiceOnly]);

  async function start() {
    if (current.current || !info || state !== "intro") return;
    const attempt: Attempt = { url, stopMic };
    current.current = attempt;
    setState("starting");
    try {
      attempt.timer = window.setTimeout(() => {
        if (current.current === attempt) fail("打开麦克风超时。请检查系统权限和输入设备，再试一次。");
      }, 30000);
      const issue = await startMic();
      if (current.current !== attempt) return;
      window.clearTimeout(attempt.timer);
      if (issue) return fail(issue);
      if (!voiceInput.hold()) return fail("没能连接本机麦克风。请确认其他窗口已结束录制，再试一次。");
      attempt.held = true;
      attempt.token = await beginEnrollment(url, voiceOnly && info.registered);
      // Cancellation can arrive while the server is still issuing a token.
      if (current.current !== attempt) return discard(attempt);
      if (!voiceInput.ready()) return fail("麦克风已关闭或连接中断，请重新录制。");
      voiceInput.arm(attempt.token);
      setState("recording");
      attempt.expiry = window.setTimeout(() => {
        if (current.current === attempt && !attempt.saving) fail("这次登记已超时，请重新录制。");
      }, info.expires_seconds * 1000);
      attempt.timer = window.setTimeout(() => void poll(attempt, info.required), 450);
    } catch {
      if (current.current === attempt) fail("暂时无法开始录制。请检查麦克风权限，并确认没有其他窗口在登记。");
    }
  }

  async function poll(attempt: Attempt, total: number) {
    if (current.current !== attempt || attempt.saving || !attempt.token) return;
    if (!voiceInput.ready()) return fail("麦克风已关闭或连接中断，请重新录制。");
    try {
      const data = await enrollmentProgress(attempt.url, attempt.token, total);
      if (current.current !== attempt || attempt.saving) return;
      if (data.phase === "failed") return fail("几句录音中的声音差异较大。请关掉外放，保持和麦克风的距离不变，再录一次。");
      setCount(data.count);
      if (data.phase === "ready") {
        // The one-time token is sufficient to commit. Keep the reservation
        // until save or cancel, but stop recording before asking for consent.
        voiceInput.arm();
        attempt.stopMic?.();
        attempt.stopMic = undefined;
        setState("ready");
        return;
      }
      setHint(data.hint === "short" ? "这句有点短。放慢一点，再读一次吧。"
        : data.hint === "unclear" ? "这句没听清。请靠近麦克风，再读一次。" : "");
      attempt.timer = window.setTimeout(() => void poll(attempt, total), 550);
    } catch {
      if (current.current === attempt) fail("录制已中断。请检查本机语音服务，再重新录制。");
    }
  }

  async function save() {
    const attempt = current.current;
    if (!attempt?.token || attempt.saving || state !== "ready") return;
    attempt.saving = true;
    setState("saving");
    try {
      await saveEnrollment(attempt.url, attempt.token);
      if (current.current !== attempt) return;
      voiceInput.saved();
      close();
      setState("saved");
    } catch {
      attempt.saving = false;
      if (current.current === attempt) fail("没收到保存确认。请重新检查本机声纹状态，避免重复录制。");
      else discard(attempt);
    }
  }

  async function retryRecording() {
    const attempt = current.current;
    if (state !== "ready" || !attempt || attempt.saving) return;
    const owner = checking.current;
    setState("checking");
    // Release the old reservation before a second start. Going back to the
    // preview leaves the microphone off and respects a subsequent cancellation.
    await close();
    if (owner && owner === checking.current) setRevision(n => n + 1);
  }

  const recording = state === "recording";
  const finished = state === "ready" || state === "saving";
  const active = state === "starting" || recording || finished;
  const replacing = voiceOnly && info?.registered;
  const micIssue = error === "麦克风未能启动，请检查输入设备和系统麦克风权限。" ||
    error === "打开麦克风超时。请检查系统权限和输入设备，再试一次。";
  return (
    <div className="voice-setup" data-voice-state={state} data-replacing={replacing || undefined}>
      <div ref={prompt} className="vs-card" aria-live="polite" aria-atomic="true">
        {state === "checking" || state === "starting" ? <>
          <LoaderCircle className="vs-loading" size={25} aria-hidden/>
          <strong>{t(state === "checking" ? "正在检查本机声纹…" : "正在打开麦克风…")}</strong>
          {state === "starting" && <p>{t("如果系统询问麦克风权限，请选择允许。")}</p>}
        </> : state === "error" ? <>
          <CircleAlert size={26} aria-hidden/>
          <strong>{t("暂时无法完成登记")}</strong>
          <p>{t(error)}</p>
          {micIssue && <p data-voice-permission>{t("在 Windows 隐私设置里允许桌面应用访问麦克风，再回来重试。")}</p>}
        </> : state === "saved" ? <>
          <CircleCheck size={32} aria-hidden/>
          <strong>{t(replacing ? "声纹已更新" : "声纹已保存在这台电脑上")}</strong>
          <p>{t(voiceOnly ? "所有角色都会使用这份声纹。想继续语音聊天时，请手动开麦。"
            : "想重新录制，可以打开「设置 & API → 麦克风与界面 → 本人声纹」。")}</p>
        </> : info && <>
          <div className="vs-caption">
            <span><Mic size={17} aria-hidden/>{t(finished ? "录制完成，麦克风已关闭" : recording ? "请读下面这句话" : "第 1 句预览")}</span>
            <span>{state === "intro" ? t("共 {0} 句", info.required) : t("已录 {0} / {1} 句", count, info.required)}</span>
          </div>
          {state !== "intro" && <div className="vs-meter" role="progressbar" aria-label={t("录制进度")}
            aria-valuenow={count} aria-valuemin={0} aria-valuemax={info.required}>
            {Array.from({ length: info.required }, (_, i) => <span key={i} className={i < count ? "complete" : ""}/>)}
          </div>}
          <strong>{t(finished ? replacing ? "要用这次录制替换原声纹吗？" : "要把声纹保存在这台电脑上吗？"
            : voiceSentences[count % voiceSentences.length])}</strong>
          <p className={recording && hint ? "vs-hint" : ""}>
            {finished ? t(replacing ? "取消会丢弃这次录制，原声纹继续生效。" : "确认保存后，她就能用声纹辨认你。取消登记会丢弃这次录制。")
              : recording ? t(hint || "按平时的语速读，读完停一停。看到新句子再继续。")
              : t("点「开始录制」才会开启麦克风。请先关闭外放，每句至少读 {0} 秒，读完停一下。", info.minimum_seconds)}
            {state === "intro" && <> {t("请在 {0} 分钟内完成并保存。", info.expires_seconds / 60)}</>}
          </p>
        </>}
      </div>
      {state !== "saved" && <p className="vs-privacy"><ShieldCheck size={18} aria-hidden/>
        <span>
          {replacing && (state === "intro" || recording) && <strong className="vs-replace">{t("保存成功后才会替换现有声纹。")}</strong>}
          {t("录音只在本机处理，不保存原声，也不会发给聊天模型。确认后仅保存声纹。")}
          {!voiceOnly && !active && <span className="vs-later">{t("以后可在「设置 & API → 麦克风与界面 → 本人声纹」补录。")}</span>}
        </span>
      </p>}
      <div className="vs-actions">
        {state === "intro" && <button type="button" className="vs-primary" data-voice-start onClick={() => void start()}>
          <Mic size={17} aria-hidden/>{t("开始录制")}</button>}
        {state === "error" && <button type="button" className="vs-primary" data-voice-retry onClick={() => setRevision(r => r + 1)}>
          <RotateCcw size={17} aria-hidden/>{t("重新检查")}</button>}
        {finished && <button type="button" className="vs-primary" data-voice-save disabled={state === "saving"} onClick={() => void save()}>
          <Check size={18} aria-hidden/>{t(state === "saving" ? "保存中…" : replacing ? "保存并替换声纹" : "保存声纹")}</button>}
        {finished && <button type="button" data-voice-retake disabled={state === "saving"} onClick={() => void retryRecording()}>
          <RotateCcw size={16} aria-hidden/>{t("从头重录")}</button>}
        {state === "saved" ? <button type="button" className="vs-primary" data-voice-next onClick={() => leave(true)}>
          {t(voiceOnly ? "返回设置" : "返回欢迎页")}<ArrowRight size={18} aria-hidden/></button>
          : active ? <button type="button" data-voice-cancel disabled={state === "saving"} onClick={() => leave(false)}>{t("取消登记")}</button>
          : <button type="button" data-voice-skip data-voice-cancel={voiceOnly || undefined} onClick={() => leave(false)}>
            {t(voiceOnly ? "取消" : "跳过录制")}</button>}
      </div>
    </div>
  );
}
