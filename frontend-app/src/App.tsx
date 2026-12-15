import { t } from "./i18n";
import React, { useCallback, useEffect, useRef, useState } from "react";
import { BootSplash } from "./components/BootSplash";
import { BottomInputBar } from "./components/BottomInputBar";
import { ComicBubble } from "./components/ComicBubble";
import { FloatingPill } from "./components/FloatingPill";
import { GlassPanel } from "./components/GlassPanel";
import { WelcomeSetup } from "./components/WelcomeSetup";
import { VoiceSetup } from "./components/VoiceSetup";
import { Live2DStage, type Live2DStageHandle } from "./components/PetStage";
import { fetchModels, switchLive2DModel } from "./services/api";
import { groupOutfits, outfitFor, outfitMenuTitle } from "./services/outfits";
import { spokenFace, supportsStarBeat } from "./services/starCat";
import { hasCore, isOrbit } from "./components/orbit/orbit";
import { MusicDance } from "./services/musicDance";
import { AudioQueuePlayer } from "./services/audioPlayer";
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
  state: { error: Error | null } = { error: null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  render() {
    if (this.state.error) {
      return (
        <div
          className="glass-panel"
          style={{ padding: 16 }}
          onMouseEnter={() => window.petApi?.updateComponentHover("glass-panel-input", true)}
          onMouseLeave={() => window.petApi?.updateComponentHover("glass-panel-input", false)}
        >
          <div style={{ fontWeight: 600, marginBottom: 8 }}>{t("控制台渲染出错")}</div>
          <div style={{ fontSize: 12, opacity: 0.75, marginBottom: 12 }}>
            {String(this.state.error.message || this.state.error)}
          </div>
          <button
            className="primary-btn"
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

const CharacterStudio = React.lazy(() => import("./components/CharacterStudio").then(m => ({ default: m.CharacterStudio })));
const setupMarker = "jikimao.welcome.v1";
type SetupState = "waiting" | "first" | "settings" | "voice" | null;

function formatMicStatus(status: string) {
  const [label, score, threshold] = status.split("\t");
  return score && threshold ? t("{0} · 相似度 {1} / 阈值 {2}", t(label), score, threshold) : t(label);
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
  const switching = useRef(false);
  const socketSkinRef = useRef<Live2DModelInfo | null>(null);
  const renderedSkinRef = useRef(modelInfo);
  renderedSkinRef.current = modelInfo;
  const [modelLoaded, setModelLoaded] = useState(false);
  const [confName, setConfName] = useState("");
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
  const hasPrint = useRef(false);
  const [peekOn, setPeekOn] = useState(false);
  const peek = useRef({ supported: false, enabled: false, revision: 0 });
  const [studioOpen, setStudioOpen] = useState(false);
  const studioGuard = useRef<((leave: () => void) => void) | null>(null);
  const leaveStudio = (next: () => void) => {
    const finish = () => { setStudioOpen(false); next(); };
    if (studioGuard.current) studioGuard.current(finish);
    else finish();
  };
  const closeConsole = () => { setStudioOpen(false); setPanelOpen(false); };
  const [roleRevision, setRoleRevision] = useState(0);
  const [panelOpen, setPanelOpen] = useState(false);
  const [inputOpen, setInputOpen] = useState(false);
  const [setup, setSetup] = useState<SetupState>(initialSetup);
  const [showVoice, setShowVoice] = useState(setup === "waiting");
  const setupOpen = setup === "first" || setup === "settings" || setup === "voice";
  // The socket and VAD callbacks outlive the wizard. Block normal capture from
  // the first render, including the gap before the enrollment token arrives.
  const micBlocked = useRef(setup === "waiting");
  const enrollmentMic = useRef(false);
  const [isBusy, setIsBusy] = useState(false);

  const welcomeShown = useRef(false);
  const [bubbleVisible, setBubbleVisible] = useState(false);
  const [bubbleThinking, setBubbleThinking] = useState(false);
  const [bubbleText, setBubbleText] = useState("");
  const [bubbleImg, setBubbleImg] = useState<string | null>(null);
  const [toolNotice, setToolNotice] = useState<ToolNotice | null>(null);
  useEffect(() => {
    if (!window.petApi?.localPort || setup || welcomeShown.current || !connected || !modelLoaded) return;
    if (panelOpen || bubbleVisible || toolNotice || inputOpen || studioOpen) {
      welcomeShown.current = true;
      return;
    }
    const timer = window.setTimeout(() => {
      welcomeShown.current = true;
      setToolNotice({ status: "completed", text: "想聊天？从托盘打开控制台，在「设置 & API」里重新连接模型。也可以按住 Ctrl + Alt 右键点我。" });
    }, 550);
    return () => window.clearTimeout(timer);
  }, [setup, connected, modelLoaded, panelOpen, bubbleVisible, toolNotice, inputOpen, studioOpen]);
  const [galleryRevision, setGalleryRevision] = useState(0);
  const [zoomImg, setZoomImg] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const stageRef = useRef<Live2DStageHandle | null>(null);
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
      backendSynthDoneRef.current = false;
      audioRef.current?.stopAll();
      stageRef.current?.quiet();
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
      voiceInput.endUtterance(); // Discard any unfinished enrollment when the device closes.
      speechInterrupt.current.invalidate();
      vad?.stop();
      setMicOn(false);
      return false;
    }
    if (!micAccess.current.ready || !vad || wsRef.current?.readyState !== WebSocket.OPEN) return false;
    const ok = await vad.start();
    if (revision !== micRevision.current || vad !== vadRef.current) return false;
    setMicOn(ok);
    if (!ok) setMicStatus("麦克风未能启动，请检查输入设备和系统麦克风权限。");
    return ok;
  }, []);

  const startSetupMic = useCallback(async () => {
    const access = micAccess.current;
    if (!access.ready) return access.issue || "本地语音识别还在准备，请稍后再试。";
    const socket = wsRef.current;
    if (!window.petApi?.localPort || !micBlocked.current || socket?.readyState !== WebSocket.OPEN ||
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
    backendSynthDoneRef.current = false;
    sendWs({ type: "frontend-playback-complete" });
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
        clearBubbleTimer();
        setBubbleThinking(false);
        setBubbleVisible(true);

        if (image) {
          hasPictureRef.current = true;
          setBubbleImg(image);
          setGalleryRevision((n) => n + 1);
        } else if (rawText.trim()) {
          setBubbleText(rawText);
          fullResponseRef.current += rawText;
        }

        if (!image) {
          const value = payload.actions?.expressions?.[0];
          const face = tapChainRef.current ? value : spokenFace(value, socketSkinRef.current, renderedSkinRef.current);
          stageRef.current?.speak(face, rawText, !!payload.audio, tapChainRef.current);
        }

        sendWs({
          type: "audio-play-start",
          display_text: payload.display_text,
        });
      },
      onVolume: (v: number) => {
        stageRef.current?.setLipSync(v);
      },
      onQueueEmpty: () => {
        stageRef.current?.quiet();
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

  const bootReady = !bootStatus || bootStatus.phase === "ready";
  useEffect(() => {
    if (setup !== "waiting" || !bootReady || !connected || !modelInfo || !modelLoaded ||
        panelOpen || studioOpen || inputOpen || zoomImg) return;
    setSetup("first");
  }, [setup, bootReady, connected, modelInfo, modelLoaded, panelOpen, studioOpen, inputOpen, zoomImg]);
  const overlayOpen = setupOpen || studioOpen || panelOpen || inputOpen || Boolean(zoomImg) || bootStatus?.phase === "error";
  const overlayOpenRef = useRef(false);
  overlayOpenRef.current = overlayOpen;

  // The native panel owns focus and mouse input even in click-through mode.
  const overlayMode = zoomImg ? "image" : setupOpen || studioOpen || panelOpen ? "panel"
    : inputOpen ? "input" : "error";
  useEffect(() => {
    window.petApi?.setOverlayOpen(overlayOpen, overlayMode);
  }, [overlayOpen, overlayMode]);

  // Global Escape shortcut closes any open overlay cleanly
  useEffect(() => {
    if (!overlayOpen || studioOpen || setupOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) {
        setZoomImg(null);
        setInputOpen(false);
        setPanelOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [overlayOpen, studioOpen, setupOpen]);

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
            welcomeShown.current = true;
            setToolNotice({ status: "error", text: access.issue });
          }
        }

        if (type === "set-model-and-conf") {
          const info = msg.model_info as Live2DModelInfo | undefined;
          if (info) {
            mayRequestInitialModel = false;
            socketSkinRef.current = info;
            setModelInfo(info);
          }
          if (typeof msg.conf_name === "string") setConfName(msg.conf_name);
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
            clearBubbleTimer();
            setToolNotice(null);
            hasPictureRef.current = false;
            setBubbleImg(null);
            setBubbleText("");
            if (!tapChainRef.current) {
              setBubbleThinking(true);
              setBubbleVisible(true);
            }
          } else if (ctrl === "conversation-chain-end") {
            setToolNotice((n) => n?.status === "running" ? null : n);
            if (!audioRef.current?.isBusy()) {
              busyRef.current = false;
              setIsBusy(false);
              if (!hasPictureRef.current && !fullResponseRef.current) hideBubble();
            }
          }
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
            // Playback can be rejected with or without an enrolled speaker.
            if (msg.decision !== "playback" && msg.decision !== "enrolling")
              hasPrint.current = msg.decision !== "off";
            const score = typeof msg.score === "number" && typeof msg.threshold === "number"
              ? [msg.score.toFixed(3), msg.threshold.toFixed(3)] : undefined;
            setMicStatus(score ? [label, ...score].join("\t") : label);
          }
        } else if (type === "tool_call_status") {
          const notice = toolFeedback(msg);
          if (notice) setToolNotice(notice);
          else if (msg.status === "completed") {
            setToolNotice((n) => n?.status === "running" ? null : n);
          }
        } else if (type === "error") {
          busyRef.current = false;
          setIsBusy(false);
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
  }, [roleRevision, bootReady, setMic, finishPlayback, hideBubble, interruptConversation, scheduleHideBubble, sendWs, settings.backendWsUrl, startWatching, stopWatching]);

  const handleSendText = useCallback(
    async (text: string, viaEnter: boolean) => {
      if (!text.trim()) return;
      if (busyRef.current) {
        interruptConversation(true);
      }
      const socket = wsRef.current;
      const manualRevision = manualWatchRevision.current;
      const images: { source: string; data: string; mime_type: string }[] = [];
      if (screenRef.current.isOn()) {
        // Release keyboard focus before frame capture can stall. Never close
        // an input bar the owner may have opened again during that await.
        if (viaEnter && inputOpen && window.petApi && /^Win/i.test(navigator.platform) &&
            socket?.readyState === WebSocket.OPEN) {
          setInputOpen(false);
        }
        const frame = await screenRef.current.inputFrame();
        if (frame) {
          images.push({ source: "screen", data: frame.dataUrl, mime_type: "image/jpeg" });
        }
      }
      const staleWatch = manualRevision !== manualWatchRevision.current;
      if (socket === wsRef.current) sendWs({ type: "text-input", text, images: staleWatch ? [] : images, staleWatch });
    },
    [inputOpen, interruptConversation, sendWs]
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

  const refreshModels = useCallback(async () => {
    const base = settings.backendHttpUrl;
    const result = await fetchModels(base);
    if (base === settingsRef.current.backendHttpUrl) setModels(result.models || []);
  }, [settings.backendHttpUrl]);

  useEffect(() => {
    if (connected && modelInfo) void refreshModels().catch(() => {});
  }, [connected, !!modelInfo, refreshModels]);

  const changeOutfit = useCallback(async (name: string) => {
    if (switching.current || name === renderedSkinRef.current?.name) return false;
    const base = settingsRef.current.backendHttpUrl;
    switching.current = true;
    setChangingOutfit(true);
    try {
      const next = await switchLive2DModel(base, name, true);
      if (base !== settingsRef.current.backendHttpUrl) return false;
      setModelInfo({ ...next.model_info, expressions: next.expressions });
      return true;
    } finally {
      switching.current = false;
      setChangingOutfit(false);
    }
  }, []);

  // Handle native right-click context menu actions from Electron
  useEffect(() => {
    if (!window.petApi?.onPetAction) return;
    return window.petApi.onPetAction((action) => {
      if (setupOpen && action !== "stop-watch") return;
      if (action === "toggle-input") {
        if (studioGuard.current) {
          leaveStudio(() => { setPanelOpen(false); setInputOpen(true); });
          return;
        }
        setInputOpen((v) => {
          setStudioOpen(false);
          const next = !v;
          if (next) setPanelOpen(false);
          return next;
        });
      } else if (action.startsWith("outfit:")) {
        const name = action.slice("outfit:".length);
        if (!models.some(m => m.name === name && outfitFor(m))) return;
        void changeOutfit(name).catch(() => setToolNotice({ status: "error", text: "换装失败，请稍后再试。" }));
      } else if (action === "open-studio") {
        setInputOpen(false);
        setPanelOpen(true);
        setStudioOpen(true);
      } else if (action === "open-panel") {
        setInputOpen(false);
        setPanelOpen(true);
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
  }, [setupOpen, sendWs, toggleMic, toggleWatching, stopWatching, togglePeek, changeOutfit, models]);

  function reloadActiveRole() {
    stopWatching();
    interruptConversation(true);
    setStudioOpen(false);
    setZoomImg(null);
    setConnected(false);
    setConfigFiles([]);
    setModels([]);
    setModelInfo(null);
    setModelLoaded(false);
    setRoleRevision(n => n + 1);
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

  function finishSetup(configured: boolean, roleChanged: boolean) {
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
    }
    welcomeShown.current = true;
    setSetup(null);
    setPanelOpen(setup === "settings");
    if (roleChanged) reloadActiveRole();
    if (setup === "first") {
      const issue = micAccess.current.issue;
      const text = configured
        ? "可以打字聊天了。按住 Ctrl + Alt 右键点我，或从托盘打开控制台。"
        : "试着问我「现在几点了？」。想接入模型，从托盘打开控制台，选「设置 & API」。";
      setToolNotice(issue ? { status: "error", text: issue } : { status: "completed", text });
    }
  }

  const handleUpdateSettings = useCallback((next: PetSettings) => {
    setSettings(next);
    saveSettings(next);
    window.petApi?.saveUiPrefs?.({ showFloatingPill: next.showFloatingPill });
  }, []);

  return (
    <div className="pet-root">
      <Live2DStage
        ref={stageRef}
        backendHttpUrl={settings.backendHttpUrl}
        modelInfo={modelInfo}
        thinking={bubbleThinking && !toolNotice}
        isBusy={() => busyRef.current}
        music={musicDance}
        onTapPart={handleTapPart}
        onModelLoaded={setModelLoaded}
        onContextMenu={() => {
          window.petApi?.showPetContextMenu?.({
            inputOpen,
            watching: watching || watchStarting,
            micOn,
            peekOn,
            showPill: settings.showFloatingPill,
            outfits: (() => {
              const grouped = groupOutfits(models, modelInfo?.name).menus;
              return grouped.map(menu => ({
                ...menu,
                title: outfitMenuTitle(menu, grouped.length, t("切换外观")),
                items: menu.items.map(item => models.some(model => model.name === item.name && !model.imported)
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
        thinking={bubbleThinking && !toolNotice}
        notice={toolNotice}
        text={bubbleText}
        imageUrl={bubbleImg}
        headRect={headRect}
        onClose={() => { setToolNotice(null); hideBubble(); }}
        onZoomImage={setZoomImg}
      />

      <BootSplash
        status={bootStatus}
        connected={connected}
        modelReady={Boolean(modelInfo) && modelLoaded}
        onRetry={() => window.petApi?.retryBoot?.()}
        onQuit={() => window.petApi?.quitApp()}
      />

      {(bootReady || connected) && prefsLoaded && settings.showFloatingPill && (
        <FloatingPill
          connected={connected}
          watching={watching || watchStarting}
          micOn={micOn}
          peekOn={peekOn}
          inputOpen={inputOpen}
          isBusy={isBusy}
          onToggleInput={() => {
            setInputOpen((v) => {
              const next = !v;
              if (next) setPanelOpen(false);
              return next;
            });
          }}
          onToggleWatch={toggleWatching}
          onToggleMic={() => void toggleMic()}
          onTogglePeek={() => void togglePeek()}
          onInterrupt={() => interruptConversation(true)}
          onOpenPanel={() => {
            setPanelOpen((v) => {
              const next = !v;
              if (next) setInputOpen(false);
              return next;
            });
          }}
        />
      )}

      {inputOpen && !panelOpen && !studioOpen && !zoomImg && (
        <div
          className="overlay-click-catch"
          onClick={() => {
            setPanelOpen(false);
            setInputOpen(false);
          }}
        />
      )}

      <BottomInputBar
        open={inputOpen}
        isBusy={isBusy}
        onSendText={(t, viaEnter) => void handleSendText(t, viaEnter)}
        onInterrupt={() => interruptConversation(true)}
        onClose={() => setInputOpen(false)}
      />

      {setupOpen && <PanelErrorBoundary onReset={() => finishSetup(false, false)}>
        <WelcomeSetup base={settings.backendHttpUrl} onFinish={finishSetup} voiceOnly={setup === "voice"}
          voice={setup === "voice" || (setup === "first" && showVoice) ?
            <VoiceSetup base={settings.backendHttpUrl} voiceOnly={setup === "voice"}
              startMic={startSetupMic} stopMic={stopSetupMic} onDone={finishVoiceSetup} /> : undefined} />
      </PanelErrorBoundary>}

      <PanelErrorBoundary onReset={() => setPanelOpen(false)}>
        <GlassPanel
          key={roleRevision}
          open={panelOpen || studioOpen}
          onVoiceSetup={window.petApi?.localPort && !setup && !micOn ? () => {
            // Register without turning on chat or discarding edits in the console.
            micWanted.current = false;
            micBlocked.current = true;
            void setMic(false);
            setSetup("voice");
          } : undefined}
          onOpenSetup={window.petApi?.localPort ? () => {
            if (watching || watchStarting) stopWatching(undefined, true);
            setPanelOpen(false);
            setSetup("settings");
          } : undefined}
          onOpenStudio={() => setStudioOpen(true)}
          onLeaveStudio={leaveStudio}
          onClose={closeConsole}
          studio={studioOpen && <React.Suspense fallback={null}><PanelErrorBoundary onReset={() => setStudioOpen(false)}>
        <CharacterStudio base={settings.backendHttpUrl}
          onClose={closeConsole} guardRef={studioGuard}
          onApply={(outfit) => {
            if (outfit) {
              setModelInfo(outfit);
              setStudioOpen(false);
              setPanelOpen(false);
              void refreshModels().catch(() => {});
              return;
            }
            setPanelOpen(false);
            reloadActiveRole();
          }} />
      </PanelErrorBoundary></React.Suspense>}
          settings={settings}
          onUpdateSettings={handleUpdateSettings}
          micStatus={formatMicStatus(micStatus)}
          activeModel={modelInfo}
          liveTransform={liveTransform}
          configFiles={configFiles}
          currentConfName={confName}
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
          models={models}
          changingOutfit={changingOutfit}
          onRefreshModels={refreshModels}
          onChangeOutfit={changeOutfit}
          onTestExpression={(idx) => stageRef.current?.setExpression(idx, true)}
          onTestMotion={(group) => stageRef.current?.playMotion(group)}
          onZoomImage={setZoomImg}
        />
      </PanelErrorBoundary>

      {zoomImg && (
        <div
          className="lightbox-backdrop"
          onClick={() => {
            setZoomImg(null);
            window.petApi?.updateComponentHover("lightbox", false);
          }}
          onMouseEnter={() => window.petApi?.updateComponentHover("lightbox", true)}
          onMouseLeave={() => window.petApi?.updateComponentHover("lightbox", false)}
        >
          <img src={zoomImg} alt="preview" className="lightbox-img" />
        </div>
      )}
    </div>
  );
};
