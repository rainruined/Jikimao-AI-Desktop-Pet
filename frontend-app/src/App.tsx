import "./components/Theme.css";
import "./components/Controls.css";
import { t } from "./i18n";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { BootSplash } from "./components/BootSplash";
import { BottomInputBar } from "./components/BottomInputBar";
import { ComicBubble } from "./components/ComicBubble";
import { ConsoleWindow, stylesReady } from "./components/ConsoleWindow";
import { FloatingPill } from "./components/FloatingPill";
import { GlassPanel, type Leave } from "./components/GlassPanel";
import { Host, useEscape } from "./components/host";
import { useColorMode, useCompanion, useTheme } from "./components/useCompanion";
import { WelcomeSetup } from "./components/WelcomeSetup";
import { VoiceSetup } from "./components/VoiceSetup";
import { Live2DStage, type Live2DStageHandle } from "./components/PetStage";
import { fetchModels, OutfitSwitchError, RoleChanged, switchLive2DModel } from "./services/api";
import { figureFor, rememberFigure } from "./services/avatars";
import { rememberedRole, rememberRole, type KnownRole } from "./services/companion";
import { firstView, viewFor, type ConsoleView, type Jump, type Subject } from "./services/consoleView";
import { changeRoster, studioRequest, type Roster } from "./services/studio";
import { awaitSetup } from "./services/welcomeSetup";
import { groupOutfits, outfitFor, outfitMenuTitle } from "./services/outfits";
import { spokenFace, supportsStarBeat } from "./services/starCat";
import { GrokPhoneCue } from "./services/grokPhone";
import { hasCore, isOrbit } from "./components/orbit/orbit";
import { MusicDance } from "./services/musicDance";
import { AudioQueuePlayer } from "./services/audioPlayer";
import { chatLog } from "./services/chatLog";
import type { PreviewActions } from "./components/StudioPreview";
import { expressionText } from "./services/expressionText";
import { loadSettings, saveSettings } from "./services/config";
import { pictureMessage, toolFeedback, type ToolNotice } from "./services/toolFeedback";
import { ScreenWatcher } from "./services/screenWatcher";
import { VadMicController } from "./services/vadMic";
import { localVoiceEndpoint, SpeechInterrupt, voiceInput } from "./services/voiceInput";
import type {
  AudioPayload,
  BootStatus,
  ConfigFileItem,
  HeadRect,
  Live2DModelInfo,
  PetSettings,
} from "./types/pet";

async function peekWindow(hwnd: string, active: () => boolean): Promise<string | null> {
  let stream: MediaStream | undefined;
  let bitmap: ImageBitmap | undefined;
  try {
    const id = await window.petApi?.getPeekWindowId?.(hwnd);
    if (!id || !/^window:\d+:\d+$/.test(id) || id.split(":")[1] !== hwnd || !active()) return null;
    const Capture = (window as unknown as {
      ImageCapture?: new (track: MediaStreamTrack) => { grabFrame(): Promise<ImageBitmap> };
    }).ImageCapture;
    if (!Capture) return null;
    stream = await navigator.mediaDevices.getUserMedia({
      audio: false,
      video: { mandatory: {
        chromeMediaSource: "desktop", chromeMediaSourceId: id, maxFrameRate: 2,
      } } as unknown as MediaTrackConstraints,
    });
    const track = stream.getVideoTracks()[0];
    if (!track || !active()) return null;
    const surface = track.getSettings().displaySurface;
    if (surface && surface !== "window") return null;
    const timer = window.setTimeout(() => track.stop(), 5000);
    try {
      bitmap = await new Capture(track).grabFrame();
    } finally {
      window.clearTimeout(timer);
    }
    if (!active() || track.readyState !== "live" || !bitmap.width || !bitmap.height) return null;
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 1280 / bitmap.width, 900 / bitmap.height);
    canvas.width = Math.round(bitmap.width * scale);
    canvas.height = Math.round(bitmap.height * scale);
    const ctx = canvas.getContext("2d");
    if (!ctx || !canvas.width || !canvas.height) return null;
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.74);
  } catch {
    return null;
  } finally {
    stream?.getTracks().forEach((track) => track.stop());
    bitmap?.close();
  }
}

class PanelErrorBoundary extends React.Component<
  { onReset: () => void; children: React.ReactNode },
  { error: Error | null }
> {
  static contextType = Host;
  declare context: React.ContextType<typeof Host>;
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    const hover = (on: boolean) => { if (this.context === window) window.petApi?.updateComponentHover("glass-panel-input", on); };
    if (this.state.error) {
      return (
        <div
          className="glass-panel panel-crash"
          onMouseEnter={() => hover(true)}
          onMouseLeave={() => hover(false)}
        >
          <div style={{ fontWeight: 600, marginBottom: 8 }}>{t("控制台渲染出错")}</div>
          <div style={{ fontSize: 12, opacity: 0.75, marginBottom: 12 }}>
            {String(this.state.error.message || this.state.error)}
          </div>
          <button
            onClick={() => {
              this.setState({ error: null });
              this.props.onReset();
            }}
          >
            {t("关闭面板")}
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const CharacterStudio = React.lazy(() => import("./components/CharacterStudio").then(async m => {
  await stylesReady();
  return { default: m.CharacterStudio };
}));

function Lightbox({ url, onClose }: { url: string; onClose: () => void }) {
  const inPetWindow = React.useContext(Host) === window;
  const hover = (on: boolean) => { if (inPetWindow) window.petApi?.updateComponentHover("lightbox", on); };
  return <div className="lightbox-backdrop" onClick={() => { onClose(); hover(false); }}
    onMouseEnter={() => hover(true)} onMouseLeave={() => hover(false)}>
    <img src={url} alt="" className="lightbox-img"/>
  </div>;
}

function LastEscape({ run }: { run?: () => void }) {
  useEscape(run);
  return null;
}
const setupMarker = "jikimao.welcome.v1";
type SetupState = "waiting" | "first" | "settings" | "voice" | null;

const grokVoiceLabels = new Map([
  ["ok", "本次由 Grok Voice 3.0 识别"],
  ["fallback", "Grok Voice 3.0 未完成识别，本次改用本机识别"],
  ["auth", "Grok Voice 3.0 授权失败，本次改用本机识别"],
  ["timeout", "Grok Voice 3.0 响应超时，本次改用本机识别"],
  ["unavailable", "Grok Voice 3.0 暂时不可用，本次改用本机识别"],
]);

function formatMicStatus(status: string, source: string) {
  const [label, score, threshold] = status.split("\t");
  const speaker = score && threshold ? t("{0} · 相似度 {1} / 阈值 {2}", t(label), score, threshold) : t(label);
  return [speaker, t(source)].filter(Boolean).join(" · ");
}

function initialSetup(): SetupState {
  if (!window.petApi?.localPort) return null;
  try {
    return window.localStorage.getItem(setupMarker) === "done" ? null : "waiting";
  } catch {
    return "waiting";
  }
}

export const App: React.FC = () => {
  const [settings, setSettings] = useState<PetSettings>(() => loadSettings());
  const [prefsLoaded, setPrefsLoaded] = useState<boolean>(() => !window.petApi?.getUiPrefs);
  const [bootStatus, setBootStatus] = useState<BootStatus | null>(() =>
    window.petApi?.getBootStatus
      ? { phase: "booting", progress: 10, text: "正在唤醒极其猫…", items: [] }
      : null
  );
  const [connected, setConnected] = useState(false);
  const [modelInfo, setModelInfo] = useState<Live2DModelInfo | null>(null);
  const [models, setModels] = useState<Live2DModelInfo[]>([]);
  const [changingOutfit, setChangingOutfit] = useState(false);
  // Identity matters even for an A → B → A switch on the same socket.
  // A late completion belongs only to the wardrobe that started it.
  const wardrobe = useRef<{ uid: string; name: string; list: number; switching: boolean;
    loading?: Promise<Live2DModelInfo[] | undefined> }>();
  const resetWardrobe = useCallback((uid?: string, name = "") => {
    wardrobe.current = uid === undefined ? undefined : { uid, name, list: 0, switching: false };
    setModels([]);
    setChangingOutfit(false);
  }, []);
  const socketSkinRef = useRef<Live2DModelInfo | null>(null);
  const renderedSkinRef = useRef(modelInfo);
  renderedSkinRef.current = modelInfo;
  const [modelLoaded, setModelLoaded] = useState(false);
  const [confName, setConfName] = useState("");
  const [confUid, setConfUid] = useState("");
  const [configFiles, setConfigFiles] = useState<ConfigFileItem[]>([]);
  const [headRect, setHeadRect] = useState<HeadRect | null>(null);
  const [liveTransform, setLiveTransform] = useState({ scale: 0.23, x: 0, y: 0 });

  const [watching, setWatching] = useState(false);
  const [watchStarting, setWatchStarting] = useState(false);
  const [micOn, setMicOn] = useState(false);
  // A manual mute lasts until the user unmutes or launches a fresh window.
  const micWanted = useRef<boolean | null>(null);
  const micRevision = useRef(0);
  // A portable socket must confirm local recognition before any microphone access.
  const micAccess = useRef({ ready: !window.petApi?.localPort, issue: "", announced: false });
  const [micStatus, setMicStatus] = useState("");
  const [recognitionSource, setRecognitionSource] = useState("");
  const hasPrint = useRef(false);
  const [peekOn, setPeekOn] = useState(false);
  const peek = useRef({ supported: false, enabled: false, revision: 0 });
  const [roleRevision, setRoleRevision] = useState(0);
  const [panelOpen, setPanelOpen] = useState(false);
  // The page outlives a change of character and a reconnect. Nobody should be
  // sent back to the first page for asking someone else to come over.
  const [view, setView] = useState<ConsoleView>(firstView);
  const studioOpen = panelOpen && view.page === "studio";
  // The studio opens on the desktop character unless it was asked to start a
  // new one, repair one who could not come, or greet one who was just made.
  const [studioTask, setStudioTask] = useState<{ key: number; create?: boolean; roleId?: string; activated?: string }>({ key: 0 });
  const startStudio = (task: { create?: boolean; roleId?: string; activated?: string } = {}) =>
    setStudioTask(last => ({ ...task, key: last.key + 1 }));
  useEffect(() => {
    if (!studioOpen) setStudioTask(last => last.create || last.roleId || last.activated ? { key: last.key + 1 } : last);
  }, [studioOpen]);
  const [subject, setSubject] = useState<Subject>();
  const [arrival, setArrival] = useState<{ role: KnownRole; revision: number }>();
  // On Windows the console is an ordinary window beside the pet. Anywhere else,
  // or if that window cannot be opened, it covers the pet instead.
  const [separate, setSeparate] = useState(() => Boolean(window.petApi?.consoleWindow));
  const [consoleFront, setConsoleFront] = useState(false);
  useEffect(() => window.petApi?.consoleWindow?.onFront(setConsoleFront), []);
  const [pageImg, setPageImg] = useState<string | null>(null);
  const [closeRequest, setCloseRequest] = useState(0);
  const deleteAsk = useRef<((role: KnownRole) => void) | null>(null);
  const [rosterRevision, setRosterRevision] = useState(0);
  const lastKnown = useRef<KnownRole>();
  lastKnown.current ??= rememberedRole() ?? { id: "", name: "" };
  const openConsole = (id?: Jump) => {
    if (id) setView(from => viewFor(id, from));
    setInputOpen(false);
    setPanelOpen(true);
    // It may be open already, behind something else or minimised.
    window.petApi?.consoleWindow?.show();
  };
  const studioGuard = useRef<Leave | null>(null);
  const panelGuard = useRef<Leave | null>(null);
  const leavePanel = useCallback<Leave>(next => {
    if (panelGuard.current) panelGuard.current(next);
    else next();
  }, []);
  const closeConsole = () => {
    setPanelOpen(false);
    setPageImg(null);
    setView(from => from.page === "studio" ? viewFor("home", from) : from);
  };
  const [inputOpen, setInputOpen] = useState(false);
  const drafts = useRef(new Map<string, string>());
  const [draftRole, setDraftRole] = useState("");
  const [introduction, setIntroduction] = useState<"chat" | "try">();
  const [connectionVersion, setConnectionVersion] = useState(0);
  const refreshCompanion = useCallback(() => setConnectionVersion(n => n + 1), []);
  const [setup, setSetup] = useState<SetupState>(initialSetup);
  const [showVoice, setShowVoice] = useState(setup === "waiting");
  const setupOpen = setup === "first" || setup === "settings" || setup === "voice";
  // The socket and VAD callbacks outlive the wizard. Block normal capture from
  // the first render, including the gap before the enrollment token arrives.
  const micBlocked = useRef(setup === "waiting");
  const enrollmentMic = useRef(false);
  const [isBusy, setIsBusy] = useState(false);

  const desktop = Boolean(window.petApi?.localPort || window.petApi?.previewMode);
  const companion = useCompanion(settings.backendHttpUrl, confUid, desktop && connected && !setup, connectionVersion);
  // One answer to "who is this about?" for the whole window. The colours, the
  // card in the rail and every page read it, so they cannot disagree.
  const shown: KnownRole = confUid ? { id: confUid, name: companion.summary.name || confName } : lastKnown.current;
  const { palette: ownPalette } = useTheme((arrival?.role ?? shown).id);
  const palette = !arrival && subject ? subject.palette : ownPalette;
  const mode = useColorMode(settings.colorMode);
  useEffect(() => {
    if (!confUid) return;
    lastKnown.current = { id: shown.id, name: shown.name };
    rememberRole(lastKnown.current);
  }, [shown.id, shown.name, confUid]);
  useEffect(() => {
    // The old character stays connected until the switch is accepted. Only the
    // next connection can end the wait.
    if (!arrival || arrival.revision === roleRevision || !confUid || !modelLoaded) return;
    const timer = window.setTimeout(() => setArrival(undefined), 240);
    return () => window.clearTimeout(timer);
  }, [arrival, roleRevision, confUid, modelLoaded]);
  useEffect(() => {
    if (!arrival) return;
    const timer = window.setTimeout(() => setArrival(undefined), 45000);
    return () => window.clearTimeout(timer);
  }, [arrival]);
  const [bubbleVisible, setBubbleVisible] = useState(false);
  const [bubbleThinking, setBubbleThinking] = useState(false);
  const [bubbleText, setBubbleText] = useState("");
  const [bubbleImg, setBubbleImg] = useState<string | null>(null);
  const [toolNotice, setToolNotice] = useState<ToolNotice | null>(null);
  // Opening the input after a profile edit must wait for the new socket's
  // identity. Never post a greeting or a sample without the owner's action.
  useEffect(() => {
    if (!introduction || setup || !connected || !modelLoaded || !confUid || panelOpen) return;
    setInputOpen(true);
    setIntroduction(undefined);
  }, [introduction, setup, connected, modelLoaded, confUid, panelOpen]);
  const [galleryRevision, setGalleryRevision] = useState(0);
  const [zoomImg, setZoomImg] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const stageRef = useRef<Live2DStageHandle | null>(null);
  // The live copy on the console's home page. It speaks while the pet is covered.
  const performer = useRef<PreviewActions | null>(null);
  const audioRef = useRef<AudioQueuePlayer | null>(null);
  const screenRef = useRef<ScreenWatcher>(new ScreenWatcher());
  const vadRef = useRef<VadMicController | null>(null);
  const busyRef = useRef(false);
  const speechInterrupt = useRef(new SpeechInterrupt());
  const watchingRef = useRef(false);
  const hasPictureRef = useRef(false);
  const backendSynthDoneRef = useRef(false);
  const fullResponseRef = useRef("");
  const lastActivityRef = useRef(Date.now());
  const lastReactAtRef = useRef(0);
  const tapChainRef = useRef(false);
  const grokPhone = useRef(new GrokPhoneCue());
  const bubbleHideTimerRef = useRef<number | null>(null);
  const relaxExprTimerRef = useRef<number | null>(null);
  const settingsRef = useRef(settings);

  settingsRef.current = settings;
  busyRef.current = isBusy;
  watchingRef.current = watching;

  useEffect(() => {
    if (!toolNotice || toolNotice.status === "running") return;
    const timer = window.setTimeout(() => setToolNotice(null), 8500);
    return () => window.clearTimeout(timer);
  }, [toolNotice]);

  const pondering = bubbleThinking && !toolNotice;
  useEffect(() => { performer.current?.ponder?.(pondering); }, [pondering]);

  const [musicDance] = useState(() => new MusicDance());
  useEffect(() => {
    const reduced = matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => musicDance.enable(settings.musicDance && !watchStarting && !watching && modelLoaded && !reduced.matches &&
      (isOrbit(modelInfo) || (hasCore() && supportsStarBeat(modelInfo))));
    sync();
    reduced.addEventListener("change", sync);
    return () => reduced.removeEventListener("change", sync);
  }, [modelInfo, modelLoaded, settings.musicDance, musicDance, watching, watchStarting]);

  const sendWs = useCallback((payload: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(payload));
    }
  }, []);

  const togglePeek = useCallback(async () => {
    const ws = wsRef.current;
    const current = peek.current;
    if (!current.supported || !ws || ws.readyState !== WebSocket.OPEN) return;
    const revision = ++current.revision;
    const next = !current.enabled;
    if (!(await window.petApi?.setWindowPeek?.(next).catch(() => false)) && next) return;
    if (revision !== current.revision || ws !== wsRef.current || ws.readyState !== WebSocket.OPEN) return;
    current.enabled = next;
    setPeekOn(next);
    sendWs({ type: "jikimao-peek-toggle", on: next, windowOnly: true });
  }, [sendWs]);

  const clearBubbleTimer = () => {
    if (bubbleHideTimerRef.current !== null) {
      window.clearTimeout(bubbleHideTimerRef.current);
      bubbleHideTimerRef.current = null;
    }
  };

  const hideBubble = useCallback(() => {
    clearBubbleTimer();
    setBubbleVisible(false);
    setBubbleThinking(false);
    setBubbleText("");
    hasPictureRef.current = false;
    setBubbleImg(null);
    window.petApi?.updateComponentHover("comic-bubble", false);
  }, []);

  const scheduleRelaxExpr = useCallback((delayMs: number) => {
    if (relaxExprTimerRef.current !== null) {
      window.clearTimeout(relaxExprTimerRef.current);
    }
    relaxExprTimerRef.current = window.setTimeout(() => {
      if (!busyRef.current && !tapChainRef.current) {
        stageRef.current?.setExpression(0);
      }
    }, delayMs);
  }, []);

  const scheduleHideBubble = useCallback(
    (textLen: number, hasImg: boolean) => {
      clearBubbleTimer();
      const ms = hasImg ? 20000 : Math.min(9000, 2600 + textLen * 55);
      bubbleHideTimerRef.current = window.setTimeout(() => {
        hideBubble();
      }, ms);
    },
    [hideBubble]
  );

  const interruptConversation = useCallback(
    (notifyBackend = true) => {
      speechInterrupt.current.stopTurn();
      grokPhone.current.end();
      backendSynthDoneRef.current = false;
      audioRef.current?.stopAll();
      stageRef.current?.quiet();
      performer.current?.quiet?.();
      if (!tapChainRef.current) chatLog.stop();
      if (notifyBackend && busyRef.current && !tapChainRef.current) {
        sendWs({ type: "interrupt-signal", text: fullResponseRef.current });
      }
      busyRef.current = false;
      setIsBusy(false);
      tapChainRef.current = false;
      fullResponseRef.current = "";
      setToolNotice(null);
      hideBubble();
    },
    [hideBubble, sendWs]
  );

  const watchOperation = useRef(0);
  const manualWatchRevision = useRef(0);
  const watchSession = useRef<string | undefined>();
  const correlatedStop = useRef(false);
  const startWatching = useCallback(async (requestId?: string) => {
    const operation = ++watchOperation.current;
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    watchSession.current = requestId;
    setWatchStarting(!screenRef.current.isOn());
    const current = () => operation === watchOperation.current && wsRef.current === ws &&
      ws.readyState === WebSocket.OPEN;
    const deadline = requestId ? window.setTimeout(() => {
      if (!current()) return;
      ++watchOperation.current;
      screenRef.current.stop();
      setToolNotice({ status: "error", text: "没有及时收到画面，已取消看屏。" });
      sendWs({ type: "jikimao-watch-frame", request_id: requestId, failed: true });
    }, 6500) : undefined;
    try {
      const ok = await screenRef.current.start(
        (frame) => {
          if (!current()) return;
          sendWs({ type: "jikimao-watch-frame", image: frame.dataUrl, changed: frame.changed });
        },
        (on) => {
          watchingRef.current = on;
          setWatchStarting(false);
          setWatching(on);
          if (!on) watchSession.current = undefined;
          // A correlated stop already revoked backend access. A second,
          // untagged "off" could invalidate a newer start on the same socket.
          if (wsRef.current === ws && !correlatedStop.current) {
            sendWs({ type: "jikimao-watch-state", on, request_id: on ? requestId : undefined });
          }
        }
      );
      if (!current()) return;
      if (!ok) {
        setWatching(false);
        setToolNotice({ status: "error", text: "没能开启看屏，请检查显示器连接或屏幕捕获权限。" });
        if (requestId) sendWs({ type: "jikimao-watch-frame", request_id: requestId, failed: true });
        return;
      }
      if (requestId) {
        const frame = await screenRef.current.firstFrame();
        if (!current()) return;
        if (!frame || !screenRef.current.isOn()) {
          screenRef.current.stop();
          setToolNotice({ status: "error", text: "没能取得画面，已停止看屏，请检查捕获状态。" });
          sendWs({ type: "jikimao-watch-frame", request_id: requestId, failed: true });
          return;
        }
        sendWs({ type: "jikimao-watch-frame", request_id: requestId, image: frame.dataUrl, changed: true });
      }
    } finally {
      window.clearTimeout(deadline);
    }
  }, [sendWs]);

  const stopWatching = useCallback((requestId?: string, manual = false) => {
    const ws = wsRef.current;
    const operation = ++watchOperation.current;
    watchSession.current = undefined;
    correlatedStop.current = Boolean(requestId) || manual;
    try {
      screenRef.current.stop();
    } finally {
      correlatedStop.current = false;
    }
    // A tray stop also supersedes earlier speech still being recognized,
    // even if there was no live track to fire an onStateChange callback.
    if (manual) sendWs({ type: "jikimao-watch-state", on: false, manual: true });
    void screenRef.current.confirmStopped().then((stopped) => {
      if (wsRef.current !== ws || operation !== watchOperation.current) return;
      if (!stopped) setToolNotice({ status: "error", text: "已停止发送画面，尚未确认采集轨道关闭。" });
      if (requestId && ws?.readyState === WebSocket.OPEN) {
        sendWs({ type: "jikimao-watch-state", request_id: requestId, on: false, failed: !stopped });
      }
    });
  }, [sendWs]);

  const toggleWatching = useCallback(() => {
    ++manualWatchRevision.current;
    if (screenRef.current.isOn() || screenRef.current.isStarting()) {
      stopWatching(undefined, true);
    } else {
      void startWatching();
    }
  }, [startWatching, stopWatching]);

  const sendMicAudio = useCallback(
    async (audio: Float32Array, enrollment?: string) => {
      if (micBlocked.current && !enrollment) return;
      const revision = micRevision.current;
      const socket = wsRef.current;
      if (!micAccess.current.ready || !socket || socket.readyState !== WebSocket.OPEN) return;
      const manualRevision = manualWatchRevision.current;
      const watching = screenRef.current.isOn();
      const ownerOnly = settingsRef.current.ownerOnly && hasPrint.current;
      const images: { source: string; data: string; mime_type: string }[] = [];
      if (!enrollment && watching) {
        const frame = await screenRef.current.inputFrame();
        if (frame) {
          images.push({ source: "screen", data: frame.dataUrl, mime_type: "image/jpeg" });
        }
      }
      // Do not mix two sentences while awaiting a screenshot or after a reconnect.
      if (revision !== micRevision.current || (micBlocked.current && !enrollment) ||
          !micAccess.current.ready || socket !== wsRef.current || socket.readyState !== WebSocket.OPEN ||
          watching !== screenRef.current.isOn() || !vadRef.current?.isRunning()) return;
      setRecognitionSource("");
      const chunkSize = 4096;
      for (let i = 0; i < audio.length; i += chunkSize) {
        const slice = audio.slice(i, Math.min(i + chunkSize, audio.length));
        sendWs({ type: "mic-audio-data", audio: Array.from(slice) });
      }
      if (enrollment) {
        sendWs({ type: "mic-audio-end", voiceEnrollment: enrollment });
        return;
      }
      const staleWatch = manualRevision !== manualWatchRevision.current;
      sendWs({ type: "mic-audio-end", images: staleWatch ? [] : images, ownerOnly: ownerOnly || watching,
        staleWatch, musicPlaying: musicDance.playing(), voiceMargin: settingsRef.current.voiceMargin });
    },
    [sendWs, musicDance]
  );

  const setMic = useCallback(async (on: boolean, purpose: "chat" | "enroll" = "chat") => {
    if (on && purpose === "chat" && micBlocked.current) return false;
    const vad = vadRef.current;
    const revision = ++micRevision.current;
    if (!on) {
      setRecognitionSource("");
      voiceInput.endUtterance(); // Discard any unfinished enrollment when the device closes.
      speechInterrupt.current.invalidate();
      vad?.stop();
      setMicOn(false);
      return false;
    }
    if (!micAccess.current.ready || !vad || wsRef.current?.readyState !== WebSocket.OPEN) return false;
    const ok = await vad.start().catch(() => false);
    if (revision !== micRevision.current || vad !== vadRef.current) return false;
    setMicOn(ok);
    if (!ok) {
      // A denial must not cause another prompt when the wizard closes or
      // the local service reconnects. Leave the user's next-launch setting alone.
      if (purpose === "chat") micWanted.current = false;
      setMicStatus("麦克风未能启动，请检查输入设备和系统麦克风权限。");
    }
    return ok;
  }, []);

  const startSetupMic = useCallback(async () => {
    const access = micAccess.current;
    if (!access.ready) return access.issue || "本地语音识别还在准备，请稍后再试。";
    const socket = wsRef.current;
    if (!(window.petApi?.localPort || window.petApi?.previewMode) || !micBlocked.current || socket?.readyState !== WebSocket.OPEN ||
        !localVoiceEndpoint(socket.url) || !localVoiceEndpoint(settingsRef.current.backendHttpUrl)) {
      return "声纹只能在本机登记，请检查连接后重试。";
    }
    enrollmentMic.current = true;
    const ok = await setMic(true, "enroll");
    return ok ? "" : "麦克风未能启动，请检查输入设备和系统麦克风权限。";
  }, [setMic]);

  const stopSetupMic = useCallback(() => {
    if (!enrollmentMic.current) return;
    enrollmentMic.current = false;
    void setMic(false);
  }, [setMic]);

  const toggleMic = useCallback(() => {
    if (!micAccess.current.ready) {
      const text = micAccess.current.issue || "正在等待本地语音识别就绪，仍可打字。";
      setToolNotice((notice) => notice ?? { status: "error", text });
      return;
    }
    if (micBlocked.current) return;
    const vad = vadRef.current;
    micWanted.current = !(vad?.isRunning() || vad?.isStarting());
    return setMic(micWanted.current);
  }, [setMic]);

  // A short silent image can finish before the server sends its final marker.
  // Whichever arrives last, acknowledge once and use the current picture state.
  const finishPlayback = useCallback(() => {
    if (!backendSynthDoneRef.current || audioRef.current?.isBusy()) return;
    grokPhone.current.end();
    backendSynthDoneRef.current = false;
    sendWs({ type: "frontend-playback-complete" });
    if (!tapChainRef.current) chatLog.finish();
    busyRef.current = false;
    setIsBusy(false);
    lastActivityRef.current = Date.now();
    if (hasPictureRef.current || fullResponseRef.current) {
      scheduleHideBubble(fullResponseRef.current.length, hasPictureRef.current);
    } else {
      hideBubble();
    }
    scheduleRelaxExpr(tapChainRef.current ? 1400 : 6000);
    tapChainRef.current = false;
  }, [hideBubble, scheduleHideBubble, scheduleRelaxExpr, sendWs]);

  // Audio player initialization
  useEffect(() => {
    const player = new AudioQueuePlayer({
      onPlayStart: (payload: AudioPayload) => {
        const rawText = payload.display_text?.text || "";
        const image = !payload.audio && pictureMessage(settingsRef.current.backendHttpUrl, rawText);
        const display = image ? "" : expressionText(rawText, socketSkinRef.current, renderedSkinRef.current);
        if (image || display.trim()) {
          clearBubbleTimer();
          setBubbleThinking(false);
          setBubbleVisible(true);
        }

        if (image) {
          hasPictureRef.current = true;
          if (!tapChainRef.current) chatLog.picture(image);
          setBubbleImg(image);
          setGalleryRevision((n) => n + 1);
        } else if (display.trim()) {
          setBubbleText(display);
          if (!tapChainRef.current) chatLog.line(display);
          fullResponseRef.current += display;
        }

        if (!image) {
          const value = payload.actions?.expressions?.[0];
          const face = tapChainRef.current ? value : spokenFace(value, socketSkinRef.current, renderedSkinRef.current);
          stageRef.current?.speak(face, rawText, !!payload.audio, tapChainRef.current);
          performer.current?.speak?.(face, rawText, !!payload.audio);
          if (grokPhone.current.line(renderedSkinRef.current, rawText)) stageRef.current?.playMotion("Phone");
        }

        sendWs({
          type: "audio-play-start",
          display_text: payload.display_text,
        });
      },
      onVolume: (v: number) => {
        stageRef.current?.setLipSync(v);
        performer.current?.lip?.(v);
      },
      onQueueEmpty: () => {
        stageRef.current?.quiet();
        performer.current?.quiet?.();
        finishPlayback();
      },
    });
    player.setVolume(settings.volume);
    audioRef.current = player;
    return () => {
      player.stopAll();
    };
  }, [finishPlayback, sendWs]);

  // Keep player volume synced
  useEffect(() => {
    audioRef.current?.setVolume(settings.volume);
  }, [settings.volume]);

  // VAD microphone initialization
  useEffect(() => {
    const vad = new VadMicController({
      positiveSpeechThreshold: settings.positiveSpeechThreshold,
      negativeSpeechThreshold: settings.negativeSpeechThreshold,
      redemptionFrames: settings.redemptionFrames,
      waitForSpeakerCheck: () => voiceInput.beginUtterance() || micBlocked.current || screenRef.current.isOn() ||
        musicDance.playing() || (settingsRef.current.ownerOnly && hasPrint.current),
      onSpeechRealStart: () => {
        if (micBlocked.current) return;
        if (busyRef.current || audioRef.current?.isBusy()) interruptConversation(true);
      },
      onSpeechProbe: (samples) => {
        // Only interrupt audible turns. Preserve thinking-time sentence merging.
        if (micBlocked.current || !micAccess.current.ready || !voiceInput.canProbe() || !(audioRef.current?.isBusy() ||
            (busyRef.current && fullResponseRef.current))) return;
        const watching = screenRef.current.isOn();
        const id = speechInterrupt.current.request(watching);
        if (id !== undefined) sendWs({ type: "mic-barge-in", id, watching,
          voiceMargin: settingsRef.current.voiceMargin, audio: Array.from(samples) });
      },
      onSpeechEnd: (audio) => {
        speechInterrupt.current.invalidate();
        const token = voiceInput.endUtterance();
        if (token !== null) void sendMicAudio(audio, token);
      },
    });
    vadRef.current = vad;
    const unbind = voiceInput.bind(
      () => micAccess.current.ready && vad.isRunning() && wsRef.current?.readyState === WebSocket.OPEN ? wsRef.current : null,
      () => { hasPrint.current = true; setMicStatus("已加载本机声纹"); },
    );
    return () => {
      unbind();
      vad.stop();
    };
  }, [interruptConversation, sendMicAudio, sendWs, musicDance]);

  // Update VAD threshold dynamically
  useEffect(() => {
    vadRef.current?.updateOptions({
      positiveSpeechThreshold: settings.positiveSpeechThreshold,
      negativeSpeechThreshold: settings.negativeSpeechThreshold,
      redemptionFrames: settings.redemptionFrames,
    });
  }, [settings.positiveSpeechThreshold, settings.negativeSpeechThreshold, settings.redemptionFrames]);

  // Load persistent desktop UI prefs (file-backed in userData/ui-prefs.json so settings survive restarts/kills!)
  useEffect(() => {
    if (!window.petApi?.getUiPrefs) return;
    let active = true;
    void window.petApi
      .getUiPrefs()
      .then((prefs) => {
        if (!active || !prefs) return;
        if (typeof prefs.showFloatingPill === "boolean") {
          setSettings((prev) => {
            const next = { ...prev, showFloatingPill: prefs.showFloatingPill as boolean };
            saveSettings(next);
            return next;
          });
        }
      })
      .finally(() => {
        if (active) setPrefsLoaded(true);
      });
    return () => {
      active = false;
    };
  }, []);

  // Subscribe to Electron silent service boot progress
  useEffect(() => {
    if (!window.petApi?.getBootStatus || !window.petApi?.onBootStatus) return;
    let active = true;
    void window.petApi.getBootStatus().then((st) => {
      if (active && st) setBootStatus(st);
    });
    const off = window.petApi.onBootStatus((st) => {
      if (active && st) setBootStatus(st);
    });
    return () => {
      active = false;
      off();
    };
  }, []);

  // Cache the confirmed outfit for the next launch even if the console stays closed.
  const outfit = modelInfo?.name;
  useEffect(() => {
    if (!modelLoaded || !confUid || !outfit || isBusy || figureFor(confUid, outfit)) return;
    const timer = window.setTimeout(() => {
      const stage = stageRef.current;
      const figure = !stage || stage.fallbackReason || stage.isDragging() ? undefined : stage.figure?.();
      if (figure) void rememberFigure(confUid, figure, outfit).catch(() => { /* Photos are optional. */ });
    }, 6000);
    return () => window.clearTimeout(timer);
  }, [modelLoaded, confUid, outfit, isBusy]);

  const bootReady = !bootStatus || bootStatus.phase === "ready";
  useEffect(() => {
    if (setup !== "waiting" || !bootReady || !connected || !modelInfo || !modelLoaded ||
        panelOpen || inputOpen || zoomImg) return;
    setSetup("first");
  }, [setup, bootReady, connected, modelInfo, modelLoaded, panelOpen, inputOpen, zoomImg]);
  const covered = !separate && (setupOpen || panelOpen);
  const overlayOpen = covered || inputOpen || Boolean(zoomImg) || bootStatus?.phase === "error";
  const overlayOpenRef = useRef(false);
  overlayOpenRef.current = overlayOpen;

  // The native panel owns focus and mouse input even in click-through mode.
  const overlayMode = zoomImg ? "image" : covered ? "panel" : inputOpen ? "input" : "error";
  useEffect(() => {
    window.petApi?.setOverlayOpen(overlayOpen, overlayMode, bootReady && setup !== "waiting");
  }, [overlayOpen, overlayMode, bootReady, setup]);

  // There is one of her. While a page that shows her is in front, she is there
  // and not on the desktop. Turn to another window and she is back at her place.
  const away = separate && consoleFront && panelOpen && !setupOpen && bootReady &&
    (Boolean(arrival) || view.page === "home" || view.page === "studio");
  useEffect(() => {
    window.petApi?.setPetAway?.(away);
    if (away) { setInputOpen(false); setZoomImg(null); }
  }, [away]);

  // Escape closes what is on top. The studio and the setup guide have their own rules.
  useEscape(overlayOpen && !(covered && (studioOpen || setupOpen)) ? () => {
    if (zoomImg) setZoomImg(null);
    else if (covered) leavePanel(closeConsole);
    else setInputOpen(false);
  } : undefined);

  // Clear stale hover on window blur / mouse leave (keeps PotPlayer Spacebar + clicks rock-solid!)
  useEffect(() => {
    const clear = () => {
      if (!overlayOpenRef.current && !stageRef.current?.isDragging()) {
        window.petApi?.clearHover();
      }
    };
    window.addEventListener("blur", clear);
    document.addEventListener("mouseleave", clear);
    return () => {
      window.removeEventListener("blur", clear);
      document.removeEventListener("mouseleave", clear);
    };
  }, []);

  // Late-night gentle sleepy idle expression (01:00 ~ 05:00)
  useEffect(() => {
    let sleepyUntil = 0;
    const timer = window.setInterval(() => {
      const now = Date.now();
      const h = new Date().getHours();
      if (h < 1 || h >= 5) return;
      if (busyRef.current || watchingRef.current || musicDance.playing() || now < sleepyUntil) return;
      if (now - lastActivityRef.current < 180000) return;
      if (Math.random() > 0.35) return;
      sleepyUntil = now + 150000;
      const sleepyIdx = modelInfo?.emotionMap?.sleepy ?? (modelInfo?.imported ? undefined : 5);
      if (sleepyIdx === undefined) return;
      stageRef.current?.setExpression(sleepyIdx);
      window.setTimeout(() => {
        const reset = modelInfo?.emotionMap?.neutral ?? (modelInfo?.imported ? undefined : 0);
        if (!busyRef.current && reset !== undefined) stageRef.current?.setExpression(reset);
      }, 18000);
    }, 45000);
    return () => window.clearInterval(timer);
  }, [modelInfo?.emotionMap]);

  // WebSocket connection + auto-reconnect (starts as soon as silent backend boot is ready)
  useEffect(() => {
    if (!bootReady) return;
    let disposed = false;
    let reconnectTimer: number | null = null;
    let micTimer: number | null = null;
    const cancelMicStart = () => {
      if (micTimer !== null) window.clearTimeout(micTimer);
      micTimer = null;
    };

    const connect = () => {
      if (disposed) return;
      const ws = new WebSocket(settings.backendWsUrl);
      wsRef.current = ws;
      micAccess.current.ready = !window.petApi?.localPort;
      micAccess.current.issue = "";
      let mayRequestInitialModel = Boolean(window.petApi?.localPort);
      let ignoredSpeech = false;

      ws.onopen = () => {
        void window.petApi?.setWindowPeek?.(false).catch(() => {});
        peek.current = { supported: false, enabled: false, revision: 0 };
        setPeekOn(false);
        if (disposed) return;
        speechInterrupt.current.beginTurn();
        setConnected(true);
        if (window.petApi?.localPort) setMicStatus("正在等待本地语音识别就绪，仍可打字。");
        ws.send(JSON.stringify({ type: "fetch-configs" }));
        musicDance.connect(sendWs);
      };

      ws.onclose = () => {
        if (disposed || wsRef.current !== ws) return;
        resetWardrobe();
        setConfUid("");
        setConfName("");
        musicDance.disconnect();
        stopWatching();
        cancelMicStart();
        void setMic(false);
        setConnected(false);
        hasPrint.current = false;
        setMicStatus("");
        interruptConversation(false);
        void window.petApi?.setWindowPeek?.(false).catch(() => {});
        peek.current.enabled = false;
        peek.current.revision++;
        setPeekOn(false);
        busyRef.current = false;
        setIsBusy(false);
        reconnectTimer = window.setTimeout(connect, 2500);
      };

      ws.onerror = () => {
        try {
          ws.close();
        } catch {
          // ignore
        }
      };

      ws.onmessage = async (ev) => {
        if (disposed || wsRef.current !== ws) return;
        let msg: Record<string, unknown>;
        try {
          msg = JSON.parse(ev.data as string);
        } catch {
          return;
        }
        const type = msg.type as string;
        if (type === "music-dance-state") {
          musicDance.receive(msg);
          return;
        }
        const failure = type === "jikimao-mic-status" && msg.decision === "unavailable"
          ? msg.reason : (type === "set-model-and-conf" || type === "config-files") ? msg.asr_unavailable : null;
        const access = micAccess.current;
        if ((failure === "runtime" || failure === "models") && !access.issue) {
          access.ready = false;
          access.issue = failure === "runtime"
            ? "本地语音识别不可用，仍可打字。请安装 Microsoft Visual C++ x64 运行库后重启极其猫。"
            : "本地语音识别文件不完整，仍可打字。请重新完整解压下载包后重启极其猫。";
          cancelMicStart();
          void setMic(false);
          hasPrint.current = false;
          setMicStatus(access.issue);
          if (!access.announced) {
            access.announced = true;
            setToolNotice({ status: "error", text: access.issue });
          }
        }

        if (type === "grok-voice-status") {
          // The socket can switch characters without remounting this handler.
          const uid = wardrobe.current?.uid;
          if (!uid || msg.role_id !== uid || ignoredSpeech || access.issue || micBlocked.current || micWanted.current === false) return;
          const label = typeof msg.status === "string" && grokVoiceLabels.get(msg.status);
          if (label) setRecognitionSource(label);
          return;
        }

        if (type === "set-model-and-conf") {
          grokPhone.current.connect(msg.conf_uid);
          const info = msg.model_info as Live2DModelInfo | undefined;
          const uid = typeof msg.conf_uid === "string" ? msg.conf_uid : "";
          const name = typeof msg.conf_name === "string" ? msg.conf_name : "";
          if (wardrobe.current?.uid !== uid || (!uid && wardrobe.current?.name !== name)) {
            ignoredSpeech = false;
            setRecognitionSource("");
            resetWardrobe(uid, name);
            setZoomImg(null);
            if (!info) {
              socketSkinRef.current = null;
              setModelInfo(null);
              setModelLoaded(false);
            }
          }
          if (info) {
            mayRequestInitialModel = false;
            socketSkinRef.current = info;
            setModelInfo(info);
          }
          setConfName(name);
          setConfUid(uid);
          chatLog.enter(uid);
          setDraftRole(uid || name);
        } else if (type === "config-files") {
          // The server normally sends the model first. Recover a missed greeting once.
          if (mayRequestInitialModel) {
            mayRequestInitialModel = false;
            sendWs({ type: "request-init-config" });
          }
          const raw = Array.isArray(msg.configs) ? msg.configs : [];
          const normalized: ConfigFileItem[] = raw
            .map((item) => {
              if (typeof item === "string") {
                return { filename: item, name: item.replace(/\.ya?ml$/i, "") };
              }
              if (item && typeof item === "object") {
                const rec = item as Record<string, unknown>;
                const filename = String(rec.filename || rec.file || "");
                const name = String(rec.name || filename.replace(/\.ya?ml$/i, ""));
                if (filename) return { filename, name };
              }
              return null;
            })
            .filter((x): x is ConfigFileItem => x !== null);
          setConfigFiles(normalized);
        } else if (type === "control") {
          const ctrl = msg.text as string;
          if (ctrl === "start-mic") {
            if (access.issue) return;
            access.ready = true;
            if (window.petApi?.localPort) setMicStatus("本地语音识别已就绪");
            micWanted.current ??= settingsRef.current.autoStartMic;
            cancelMicStart();
            if (micWanted.current && !micBlocked.current) {
              micTimer = window.setTimeout(() => {
                micTimer = null;
                if (!disposed && wsRef.current === ws && micWanted.current) void setMic(true);
              }, 600);
            }
          } else if (ctrl === "stop-mic") {
            cancelMicStart();
            void setMic(false);
          } else if (ctrl === "conversation-chain-start") {
            speechInterrupt.current.beginTurn();
            const now = Date.now();
            busyRef.current = true;
            setIsBusy(true);
            backendSynthDoneRef.current = false;
            fullResponseRef.current = "";
            lastActivityRef.current = now;
            // The touch TTS queue may return after the next normal turn starts.
            tapChainRef.current = msg.source === "tap";
            grokPhone.current.begin(tapChainRef.current);
            clearBubbleTimer();
            setToolNotice(null);
            hasPictureRef.current = false;
            setBubbleImg(null);
            setBubbleText("");
            if (!tapChainRef.current) {
              chatLog.begin();
              setBubbleThinking(true);
              setBubbleVisible(true);
            }
          } else if (ctrl === "conversation-chain-end") {
            setToolNotice((n) => n?.status === "running" ? null : n);
            if (!audioRef.current?.isBusy()) {
              busyRef.current = false;
              setIsBusy(false);
              if (!tapChainRef.current) chatLog.finish();
              if (!hasPictureRef.current && !fullResponseRef.current) hideBubble();
            }
          }
        } else if (type === "user-input-transcription") {
          if (typeof msg.text === "string" && !micBlocked.current) chatLog.hear(msg.text);
        } else if (type === "mic-barge-in-result") {
          if (!micBlocked.current && speechInterrupt.current.accept(msg.id, screenRef.current.isOn(), msg.confirmed) &&
              voiceInput.canProbe() && (busyRef.current || audioRef.current?.isBusy())) {
            interruptConversation(true);
          }
        } else if (type === "jikimao-mic-status") {
          if (access.issue) return;
          if (msg.decision === "ready" || msg.decision === "off") access.ready = true;
          const labels = new Map([
            ["ready", "已加载本机声纹"], ["off", "未登记声纹，普通麦克风模式"],
            ["enrolling", "正在登记声纹"], ["unverified", "声纹无法核验，已忽略"],
            ["owner", "已识别为本人"], ["stranger", "未匹配本人声纹"],
            ["playback", "桌面外放，已忽略"], ["self", "桌宠回声，已忽略"],
          ]);
          const label = labels.get(String(msg.decision));
          if (label) {
            ignoredSpeech = ["enrolling", "unverified", "playback", "self", "stranger"].includes(String(msg.decision));
            if (ignoredSpeech) setRecognitionSource("");
            // Playback can be rejected with or without an enrolled speaker.
            if (msg.decision !== "playback" && msg.decision !== "enrolling")
              hasPrint.current = msg.decision !== "off";
            const score = typeof msg.score === "number" && typeof msg.threshold === "number"
              ? [msg.score.toFixed(3), msg.threshold.toFixed(3)] : undefined;
            setMicStatus(score ? [label, ...score].join("\t") : label);
          }
        } else if (type === "tool_call_status") {
          const notice = toolFeedback(msg);
          if (notice) { setToolNotice(notice); chatLog.note(notice); }
          else if (msg.status === "completed") {
            setToolNotice((n) => n?.status === "running" ? null : n);
          }
        } else if (type === "error") {
          busyRef.current = false;
          setIsBusy(false);
          chatLog.fail();
          setToolNotice((n) => n?.status === "running" ? { status: "error", text: "操作中断，请检查结果。" } : n);
          if (!audioRef.current?.isBusy()) {
            if (hasPictureRef.current) scheduleHideBubble(0, true);
            else hideBubble();
          }
        } else if (type === "audio") {
          if (!speechInterrupt.current.acceptsAudio()) return;
          audioRef.current?.enqueue(msg as unknown as AudioPayload);
        } else if (type === "backend-synth-complete") {
          if (!speechInterrupt.current.acceptsAudio()) return;
          backendSynthDoneRef.current = true;
          finishPlayback();
        } else if (type === "interrupt-signal") {
          interruptConversation(false);
        } else if (type === "jikimao-screen") {
          if (msg.on === true) {
            const requestId = typeof msg.request_id === "string" ? msg.request_id : undefined;
            screenRef.current.requestFromChat(
              () => !disposed && wsRef.current === ws && ws.readyState === WebSocket.OPEN,
              () => { void startWatching(requestId); },
              Boolean(requestId),
            );
          } else if (msg.on === false) {
            if (msg.cancel_request_id !== undefined && msg.cancel_request_id !== watchSession.current) return;
            stopWatching(typeof msg.request_id === "string" ? msg.request_id : undefined);
          }
        } else if (type === "jikimao-request-watch-comment") {
          if (typeof msg.token !== "string" || !/^[a-f0-9]{32}$/.test(msg.token)) return;
          const operation = watchOperation.current;
          const available = () => screenRef.current.isOn() && operation === watchOperation.current &&
            !busyRef.current && !audioRef.current?.isBusy() && !overlayOpenRef.current;
          const frame = available() ? await screenRef.current.captureFrame(960, 0.70, false).catch(() => null) : null;
          if (disposed || wsRef.current !== ws) return;
          if (!frame || !available()) {
            // A deliberate decline also revokes the old-client fallback for this token.
            sendWs({ type: "ai-speak-signal", token: msg.token, declined: true });
            return;
          }
          const images = [{ source: "screen", data: frame.dataUrl, mime_type: "image/jpeg" }];
          sendWs({ type: "ai-speak-signal", token: msg.token, images });
        } else if (type === "jikimao-request-window-peek") {
          const { token, hwnd } = msg;
          if (typeof token !== "string" || !/^[a-f0-9]{32}$/.test(token) ||
              typeof hwnd !== "string" || !/^[1-9]\d{0,19}$/.test(hwnd)) return;
          const state = peek.current;
          const revision = state.revision;
          const started = performance.now();
          const active = () => !disposed && wsRef.current === ws && ws.readyState === WebSocket.OPEN &&
            state === peek.current && state.enabled && state.supported && revision === state.revision &&
            !screenRef.current.isOn() && !busyRef.current && performance.now() - started < 9000;
          if (!active()) return;
          const image = await peekWindow(hwnd, active);
          if (image && active()) sendWs({ type: "jikimao-idle-peek-frame", image, token, hwnd });
        } else if (type === "jikimao-peek-state" && wsRef.current === ws && !disposed) {
          const state = peek.current;
          if (msg.windowOnly === true) state.supported = true;
          if (msg.on !== true || msg.windowOnly !== true) {
            void window.petApi?.setWindowPeek?.(false).catch(() => {});
            state.enabled = false;
            state.revision++;
            setPeekOn(false);
          }
        }
      };
    };

    connect();
    return () => {
      disposed = true;
      musicDance.disconnect();
      cancelMicStart();
      void setMic(false);
      stopWatching();
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer);
      try {
        wsRef.current?.close();
      } catch {
        // ignore
      }
      wsRef.current = null;
    };
  }, [roleRevision, bootReady, resetWardrobe, setMic, finishPlayback, hideBubble, interruptConversation, scheduleHideBubble, sendWs, settings.backendWsUrl, startWatching, stopWatching]);

  const handleSendText = useCallback(
    async (text: string, viaEnter: boolean) => {
      const socket = wsRef.current;
      const sender = wardrobe.current;
      if (!text.trim() || !socket || socket.readyState !== WebSocket.OPEN || !sender) return false;
      if (busyRef.current) {
        interruptConversation(true);
      }
      const manualRevision = manualWatchRevision.current;
      const images: { source: string; data: string; mime_type: string }[] = [];
      if (screenRef.current.isOn()) {
        // Release keyboard focus before frame capture can stall. Never close
        // an input bar the owner may have opened again during that await.
        if (viaEnter && inputOpen && window.petApi && /^Win/i.test(navigator.platform) &&
            socket?.readyState === WebSocket.OPEN) {
          setInputOpen(false);
        }
        const frame = await screenRef.current.inputFrame().catch(() => null);
        if (frame) {
          images.push({ source: "screen", data: frame.dataUrl, mime_type: "image/jpeg" });
        }
      }
      const staleWatch = manualRevision !== manualWatchRevision.current;
      if (socket !== wsRef.current || sender !== wardrobe.current || socket.readyState !== WebSocket.OPEN) return false;
      try {
        socket.send(JSON.stringify({ type: "text-input", text, images: staleWatch ? [] : images, staleWatch }));
        chatLog.say(text);
        return true;
      } catch { return false; }
    },
    [inputOpen, interruptConversation]
  );

  const handleTapPart = useCallback(
    (part: "head" | "body", count: number) => {
      const now = Date.now();
      if (busyRef.current || now - lastReactAtRef.current < 1500) return;
      lastReactAtRef.current = now;
      lastActivityRef.current = now;
      sendWs({ type: "jikimao-tap", part, count });
    },
    [sendWs]
  );

  const loadOutfits = useCallback(async (reuse = false) => {
    const scope = wardrobe.current;
    if (!scope || scope.uid !== confUid) return;
    if (reuse && scope.loading) return scope.loading;
    const base = settings.backendHttpUrl;
    const seq = ++scope.list;
    const current = () => wardrobe.current === scope && seq === scope.list && base === settingsRef.current.backendHttpUrl;
    const pending = fetchModels(base, scope.uid || undefined).then(result => {
      if (!current()) return;
      const rows = result.models || [];
      setModels(rows);
      return rows;
    }, error => {
      if (current()) throw error;
      return undefined;
    });
    scope.loading = pending;
    try { return await pending; }
    finally {
      if (scope.loading === pending) scope.loading = undefined;
    }
  }, [settings.backendHttpUrl, confUid, confName]);
  const refreshModels = useCallback(async () => { await loadOutfits(); }, [loadOutfits]);

  useEffect(() => {
    if (connected && modelInfo) void refreshModels().catch(() => {});
  }, [connected, !!modelInfo, refreshModels]);

  // Native menus outlive a render. Two characters can own the same outfit,
  // so checking its name alone cannot authorize a click after a role switch.
  const outfitMenu = useRef<{ scope: typeof wardrobe.current }>();
  const outfitNotice = useRef<ToolNotice>();
  const changeOutfit = useCallback(async (name: string) => {
    const scope = wardrobe.current;
    if (!scope || scope.uid !== confUid || scope.switching || name === renderedSkinRef.current?.name) return false;
    const base = settingsRef.current.backendHttpUrl;
    const current = () => wardrobe.current === scope && base === settingsRef.current.backendHttpUrl;
    scope.switching = true;
    setChangingOutfit(true);
    try {
      const next = await switchLive2DModel(base, name, true, scope.uid || undefined);
      if (!current()) return false;
      const previous = outfitNotice.current;
      if (previous) setToolNotice(last => last === previous ? null : last);
      setModelInfo({ ...next.model_info, expressions: next.expressions });
      return true;
    } catch (error) {
      if (!current()) return false;
      if (error instanceof RoleChanged || (error instanceof OutfitSwitchError && error.status === 404)) {
        setModels([]);
        void refreshModels().catch(() => {});
      }
      throw error;
    } finally {
      if (wardrobe.current === scope) {
        scope.switching = false;
        setChangingOutfit(false);
      }
    }
  }, [confUid, refreshModels]);

  // Handle native right-click context menu actions from Electron
  useEffect(() => {
    if (!window.petApi?.onPetAction) return;
    return window.petApi.onPetAction((action) => {
      if (action === "panel-gone") {
        // The window went away by itself. Nothing may wait inside an invisible one.
        if (setupOpen) setSeparate(false);
        else closeConsole();
        return;
      }
      if (action === "close-panel") {
        if (setupOpen) { setCloseRequest(n => n + 1); return; }
        leavePanel(closeConsole);
        // Still open after that: it has a question to ask, so let it be seen.
        window.setTimeout(() => { if (panelGuard.current) window.petApi?.consoleWindow?.show(); }, 60);
        return;
      }
      if (setupOpen && action !== "stop-watch") {
        if (action === "open-panel") window.petApi?.consoleWindow?.show();
        return;
      }
      if (action === "toggle-input") {
        toggleInput();
      } else if (action.startsWith("outfit:")) {
        const name = action.slice("outfit:".length);
        const scope = wardrobe.current;
        if (!scope || scope.switching || (outfitMenu.current && outfitMenu.current.scope !== scope)) return;
        const wear = async () => {
          const available = models.length ? models : await loadOutfits(true);
          if (scope !== wardrobe.current || !available?.some(m => m.name === name && outfitFor(m))) return;
          await changeOutfit(name);
        };
        void wear().catch(error => {
          if (scope !== wardrobe.current) return;
          const text = error instanceof RoleChanged ? "角色已切换，请重新打开菜单选择立绘。"
            : error instanceof OutfitSwitchError ? error.message : "换装失败，请稍后再试。";
          outfitNotice.current = { status: "error", text };
          setToolNotice(outfitNotice.current);
        });
      } else if (action === "open-studio") {
        leavePanel(() => openConsole("studio"));
      } else if (action === "open-panel") {
        openConsole();
      } else if (action === "stop-watch") {
        ++manualWatchRevision.current;
        stopWatching(undefined, true);
      } else if (action === "toggle-watch") {
        toggleWatching();
      } else if (action === "toggle-mic") {
        void toggleMic();
      } else if (action === "toggle-peek") {
        void togglePeek();
      } else if (action === "toggle-pill") {
        setSettings((prev) => {
          const next = { ...prev, showFloatingPill: !prev.showFloatingPill };
          saveSettings(next);
          window.petApi?.saveUiPrefs?.({ showFloatingPill: next.showFloatingPill });
          if (!next.showFloatingPill) {
            window.petApi?.updateComponentHover("floating-pill", false);
          }
          return next;
        });
      } else if (action === "reset-pos") {
        stageRef.current?.resetPosition();
      }
    });
  }, [setupOpen, sendWs, toggleMic, toggleWatching, stopWatching, togglePeek, changeOutfit, loadOutfits, models, leavePanel, separate]);

  // With a window of its own the console can stay open next to the text box.
  function toggleInput() {
    if (separate) setInputOpen(open => !open);
    else leavePanel(() => { closeConsole(); setInputOpen(open => !open); });
  }

  function reloadActiveRole(createdRoleId?: string) {
    stopWatching();
    interruptConversation(true);
    startStudio({ activated: createdRoleId });
    setZoomImg(null);
    setConnected(false);
    setConfigFiles([]);
    resetWardrobe();
    socketSkinRef.current = null;
    setModelInfo(null);
    setModelLoaded(false);
    setConfName("");
    setConfUid("");
    setDraftRole("");
    setRecognitionSource("");
    setRoleRevision(n => n + 1);
  }

  // Returns a reason when she cannot come. Nothing changes in that case: the
  // console goes back to the character who never left the desktop.
  async function switchRole(role: KnownRole): Promise<string> {
    if (role.id === confUid) { startStudio(); return ""; }
    setArrival({ role: { id: role.id, name: role.name }, revision: roleRevision });
    try {
      const result = await awaitSetup(studioRequest<{ active: string }>(settings.backendHttpUrl, "/switch",
        { role_id: role.id, active_role_id: confUid }), 30000);
      if (result.active !== role.id) throw new Error();
      reloadActiveRole();
      return "";
    } catch (cause) {
      setArrival(undefined);
      const { message } = cause as { message?: unknown };
      return typeof message === "string" && message || "角色切换失败，请刷新后重试。";
    }
  }

  // Whoever is on the desktop hands over to the original character first.
  async function deleteRole(role: KnownRole, heir?: KnownRole): Promise<Roster> {
    const here = role.id === confUid;
    if (here && heir) setArrival({ role: { id: heir.id, name: heir.name }, revision: roleRevision });
    try {
      const roster = await awaitSetup(changeRoster(settings.backendHttpUrl, "delete", role.id, confUid), 30000);
      if (here) reloadActiveRole();
      else if (subject?.id === role.id) startStudio();
      return roster;
    } catch (cause) {
      if (here) setArrival(undefined);
      throw cause;
    }
  }

  function finishVoiceSetup(saved: boolean) {
    stopSetupMic();
    setShowVoice(false);
    if (setup === "voice") {
      micBlocked.current = false;
      setSetup(null);
    }
    if (saved && !micAccess.current.issue) {
      hasPrint.current = true;
      setMicStatus("已加载本机声纹");
    }
  }

  function finishSetup(_configured: boolean, roleChanged: boolean, intent: "chat" | "try" | "dismiss" = "dismiss") {
    if (setup === "voice") return finishVoiceSetup(false);
    if (setup === "first") {
      stopSetupMic();
      // Enrollment is optional. A separate explicit startup preference controls chat capture.
      micBlocked.current = false;
      try {
        window.localStorage.setItem(setupMarker, "done");
        window.localStorage.removeItem("jikimao.voicePending.v1");
      } catch { /* session only */ }
      if (micWanted.current && !roleChanged) void setMic(true);
    } else if (setup === "settings") {
      micBlocked.current = false;
      if (micWanted.current && !roleChanged) void setMic(true);
    }
    setSetup(null);
    setPanelOpen(setup === "settings" && intent === "dismiss");
    if (roleChanged) reloadActiveRole();
    if (intent !== "dismiss") setIntroduction(intent);
    if (setup === "first" && micAccess.current.issue) {
      setToolNotice({ status: "error", text: micAccess.current.issue });
    }
  }

  const handleUpdateSettings = useCallback((next: PetSettings) => {
    setSettings(next);
    saveSettings(next);
    window.petApi?.saveUiPrefs?.({ showFloatingPill: next.showFloatingPill });
  }, []);

  const consoleOpen = setupOpen || panelOpen;
  const consolePages = (ready: boolean) => <>
      {ready && setupOpen && <PanelErrorBoundary onReset={() => finishSetup(false, false)}>
        <WelcomeSetup base={settings.backendHttpUrl} onFinish={finishSetup} voiceOnly={setup === "voice"} closeRequest={closeRequest}
          expectedRoleId={confUid}
          shownRoleId={(arrival?.role ?? shown).id}
          onSwitchRole={setup === "first" ? id => {
            setArrival({ role: { id, name: "" }, revision: roleRevision });
            reloadActiveRole();
          } : undefined}
          portraitModel={modelInfo?.name}
          getPortrait={modelLoaded && confUid && modelInfo && (!arrival || arrival.role.id === confUid)
            ? () => stageRef.current?.portrait?.() : undefined}
          voice={setup === "voice" || (setup === "first" && showVoice) ?
            <VoiceSetup base={settings.backendHttpUrl} voiceOnly={setup === "voice"}
              startMic={startSetupMic} stopMic={stopSetupMic} onDone={finishVoiceSetup} /> : undefined} />
      </PanelErrorBoundary>}
      <PanelErrorBoundary onReset={closeConsole}>
        <GlassPanel
          view={view}
          onView={setView}
          shown={shown}
          subject={arrival ? undefined : subject}
          arriving={arrival?.role}
          guardRef={panelGuard}
          studioGuard={studioGuard}
          companion={companion}
          onRefreshCompanion={refreshCompanion}
          onOpenChat={() => { closeConsole(); setInputOpen(true); }}
          busy={isBusy}
          drafts={drafts.current}
          draftKey={JSON.stringify([settings.backendHttpUrl, draftRole])}
          onSend={text => handleSendText(text, false)}
          onInterrupt={() => interruptConversation(true)}
          speech={bubbleVisible ? bubbleText : ""}
          petHidden={away || !separate}
          notice={toolNotice}
          performer={performer}
          onSwitchRole={switchRole}
          onCreateRole={() => { startStudio({ create: true }); openConsole("studio"); }}
          onDeleteRole={deleteRole}
          deleteRef={deleteAsk}
          onRosterChange={() => setRosterRevision(n => n + 1)}
          onRepairRole={roleId => { startStudio({ roleId }); openConsole("studio"); }}
          getFigure={() => stageRef.current?.figure?.()}
          fallbackReason={stageRef.current?.fallbackReason}
          modelReady={modelLoaded}
          connected={connected}
          micOn={micOn}
          onToggleMic={toggleMic}
          watching={watching || watchStarting}
          onToggleWatch={toggleWatching}
          open={panelOpen && ready}
          onVoiceSetup={desktop && !setup && localVoiceEndpoint(settings.backendHttpUrl) &&
            localVoiceEndpoint(settings.backendWsUrl) ? () => {
            // Stop capture before showing enrollment. Leave chat muted even if the wizard is cancelled.
            if (watching || watchStarting) stopWatching(undefined, true);
            micWanted.current = false;
            micBlocked.current = true;
            void setMic(false);
            setSetup("voice");
          } : undefined}
          onOpenSetup={window.petApi?.localPort ? () => {
            if (watching || watchStarting) stopWatching(undefined, true);
            micWanted.current = !!vadRef.current?.isRunning();
            micBlocked.current = true;
            void setMic(false);
            setPanelOpen(false);
            setSetup("settings");
          } : undefined}
          onClose={closeConsole}
          studio={studioOpen && <React.Suspense fallback={null}><PanelErrorBoundary onReset={() => openConsole("home")}>
        <CharacterStudio base={settings.backendHttpUrl} key={studioTask.key}
          create={studioTask.create}
          initialRole={studioTask.roleId}
          justActivated={studioTask.activated}
          onSubject={setSubject}
          onConfigureConnection={() => openConsole("model")}
          onRosterChange={refreshCompanion}
          onDelete={role => deleteAsk.current?.(role)}
          rosterRevision={rosterRevision}
          onClose={closeConsole} guardRef={studioGuard}
          onApply={(outfit, newcomer) => {
            if (outfit && wardrobe.current?.uid === confUid) {
              resetWardrobe(confUid, confName);
              setModelInfo(outfit);
              closeConsole();
              void refreshModels().catch(() => {});
              return;
            }
            // Someone new gets the console at once and can be connected without
            // another visit. An edit to the current character closes it to show her.
            if (newcomer) setArrival({ role: newcomer, revision: roleRevision });
            else closeConsole();
            reloadActiveRole(newcomer?.id);
          }} />
      </PanelErrorBoundary></React.Suspense>}
          settings={settings}
          onUpdateSettings={handleUpdateSettings}
          micStatus={formatMicStatus(micStatus, recognitionSource)}
          activeModel={modelInfo}
          liveTransform={liveTransform}
          configFiles={configFiles}
          currentConfName={confName}
          currentConfUid={confUid}
          galleryRevision={galleryRevision}
          onSwitchCharacterConfig={(file) => {
            stopWatching();
            interruptConversation(true);
            setZoomImg(null);
            sendWs({ type: "switch-config", file });
          }}
          onLiveTransformChange={(scale, x, y) => {
            setLiveTransform({ scale, x, y });
            stageRef.current?.applyLiveTransform(scale, x, y);
          }}
          onResetPosition={() => stageRef.current?.resetPosition()}
          onDefaultSaved={place => setModelInfo(info => info &&
            { ...info, kScale: place.scale, initialXshift: place.x, initialYshift: place.y })}
          models={models}
          changingOutfit={changingOutfit}
          onRefreshModels={refreshModels}
          onChangeOutfit={changeOutfit}
          onTestExpression={(idx) => stageRef.current?.setExpression(idx, true)}
          onTestMotion={(group) => stageRef.current?.playMotion(group)}
          onZoomImage={separate ? setPageImg : setZoomImg}
        />
      </PanelErrorBoundary>
      {separate && ready && pageImg && <Lightbox url={pageImg} onClose={() => setPageImg(null)}/>}
      {separate && <LastEscape run={panelOpen && !studioOpen && !setupOpen ? () => {
        if (pageImg) setPageImg(null); else leavePanel(closeConsole);
      } : undefined}/>}
  </>;

  return (
    <div className="pet-root" data-theme={palette} data-mode={mode} data-away={away || undefined}>
      <Live2DStage
        ref={stageRef}
        backendHttpUrl={settings.backendHttpUrl}
        modelInfo={modelInfo}
        thinking={pondering}
        isBusy={() => busyRef.current}
        music={musicDance}
        onTapPart={handleTapPart}
        onModelLoaded={setModelLoaded}
        onContextMenu={async () => {
          // Reuse the initial read, or recover a failed one. Keep the rest of
          // the context menu available even if the local service stalls.
          const scope = wardrobe.current;
          const request = { scope };
          outfitMenu.current = request;
          let available = models;
          if (!available.length && scope) {
            let timer = 0;
            try {
              available = await Promise.race([loadOutfits(true), new Promise<undefined>(resolve => {
                timer = window.setTimeout(() => resolve(undefined), 500);
              })]) ?? [];
            } catch { /* A later right-click can retry. */ }
            finally { window.clearTimeout(timer); }
            if (scope !== wardrobe.current || outfitMenu.current !== request) return;
          }
          window.petApi?.showPetContextMenu?.({
            inputOpen,
            watching: watching || watchStarting,
            micOn,
            peekOn,
            showPill: settings.showFloatingPill,
            outfits: (() => {
              const grouped = groupOutfits(available, renderedSkinRef.current?.name).menus;
              return grouped.map(menu => ({
                ...menu,
                title: outfitMenuTitle(menu, grouped.length, t("切换外观")),
                items: menu.items.map(item => available.some(model => model.name === item.name && !model.imported)
                  ? { ...item, label: t(item.label) } : item),
              }));
            })(),
          });
        }}
        onHeadRectChange={setHeadRect}
        onTransformChange={(scale, x, y) => setLiveTransform({ scale, x, y })}
      />

      <ComicBubble
        visible={bubbleVisible || Boolean(toolNotice)}
        thinking={pondering}
        notice={toolNotice}
        text={bubbleText}
        imageUrl={bubbleImg}
        headRect={headRect}
        onClose={() => { setToolNotice(null); hideBubble(); }}
        onZoomImage={setZoomImg}
      />

      {/* A change of character has its own picture. This card is for launch and
          for failures, and never sits on top of a page someone is using. */}
      {(separate || !panelOpen || !bootReady) && !arrival && <BootSplash
        role={shown}
        outfit={connected && confUid ? modelInfo?.name : undefined}
        status={bootStatus}
        connected={connected}
        modelReady={Boolean(modelInfo) && modelLoaded}
        onRetry={() => window.petApi?.retryBoot?.()}
        onQuit={() => window.petApi?.quitApp()}
      />}

      {(bootReady || connected) && prefsLoaded && settings.showFloatingPill && (
        <FloatingPill
          connected={connected}
          watching={watching || watchStarting}
          micOn={micOn}
          peekOn={peekOn}
          inputOpen={inputOpen}
          isBusy={isBusy}
          onToggleInput={() => { if (!setupOpen) toggleInput(); }}
          onToggleWatch={toggleWatching}
          onToggleMic={() => void toggleMic()}
          onTogglePeek={() => void togglePeek()}
          onInterrupt={() => interruptConversation(true)}
          onOpenPanel={() => {
            if (setupOpen) return;
            if (panelOpen && !separate) leavePanel(closeConsole);
            else openConsole();
          }}
        />
      )}

      {inputOpen && !covered && !zoomImg && <div className="overlay-click-catch" onClick={() => setInputOpen(false)}/>}

      <BottomInputBar
        key={JSON.stringify([settings.backendHttpUrl, draftRole])}
        drafts={drafts.current}
        draftKey={JSON.stringify([settings.backendHttpUrl, draftRole])}
        open={inputOpen}
        isBusy={isBusy}
        connected={connected && Boolean(wardrobe.current)}
        roleId={confUid}
        roleName={companion.summary.name || confName}
        chatState={desktop ? companion.summary.state : undefined}
        onConnect={desktop && confUid ? () => openConsole("model") : undefined}
        onExpand={desktop && confUid ? () => openConsole("chat") : undefined}
        onSendText={handleSendText}
        onInterrupt={() => interruptConversation(true)}
        onClose={() => setInputOpen(false)}
      />

      {separate ? <ConsoleWindow open={consoleOpen} theme={palette} mode={mode} onFail={() => setSeparate(false)}>{consolePages}</ConsoleWindow>
        : consolePages(true)}

      {zoomImg && <Lightbox url={zoomImg} onClose={() => setZoomImg(null)}/>}
    </div>
  );
};
