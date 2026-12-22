export interface ConfigFileItem {
  filename: string;
  name: string;
}

export interface ModelExpression {
  index: number;
  name: string;
}

export interface OutfitMenu {
  group: string;
  title: string;
  items: Array<{ name: string; label: string; order: number; checked: boolean }>;
}

export interface Live2DModelInfo {
  imported?: boolean;
  touch?: { head: string; body: string };
  outfit?: { group: string; title: string; label: string; order?: number };
  name: string;
  label?: string;
  description?: string;
  url: string;
  kScale: number;
  initialXshift?: number;
  initialYshift?: number;
  kXOffset?: number;
  idleMotionGroupName?: string;
  motionGroups?: string[];
  emotionMap?: Record<string, number>;
  tapMotions?: Record<string, Record<string, number>>;
  expressions?: ModelExpression[];
  reactionProfile?: "starcat";
  expressionOverrides?: Array<Record<string, number>>;
  active?: boolean;
}

export interface AudioPayload {
  audio: string | null;
  volumes: number[];
  slice_length: number;
  display_text?: {
    text: string;
    name?: string;
    avatar?: string;
  };
  actions?: {
    expressions?: (number | string)[];
  };
}

export interface ChatMessageItem {
  role: "human" | "ai";
  content: string;
  timestamp?: string;
  name?: string;
}

export interface GalleryImageItem {
  name: string;
  url: string;
  mtime: number;
  size_kb: number;
}

export interface LLMConfigInfo {
  role_id?: string;
  role_name?: string;
  active_role_id?: string;
  connection_revision?: string;
  grok_dual?: boolean;
  grok_voice?: boolean;
  connection_roles?: {id: string; name: string; model: string; grok_dual?: boolean; needs_setup?: boolean}[];
  key_storage?: "none" | "session" | "installed" | "protected";
  remember_key?: boolean;
  can_remember_key?: boolean;
  needs_key?: boolean;
  needs_proxy_ack?: boolean;
  invalid_connection?: boolean;
  local_model?: boolean;
  use_for_background?: boolean;
  provider: string;
  base_url: string;
  model: string;
  temperature: number;
  api_key_masked: string;
}

export interface VoiceSpeakerItem {
  id: number;
  label: string;
}

export interface HeadRect {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface PetSettings {
  backendHttpUrl: string;
  backendWsUrl: string;
  volume: number;
  positiveSpeechThreshold: number;
  negativeSpeechThreshold: number;
  redemptionFrames: number;
  autoStartMic: boolean;
  ownerOnly: boolean;
  voiceMargin: number;
  showFloatingPill: boolean;
  musicDance: boolean;
  colorMode: "system" | "light" | "dark";
}

export interface BootServiceItem {
  id: string;
  label: string;
  ready: boolean;
  error?: string;
}

export interface BootStatus {
  phase: "booting" | "ready" | "error";
  progress: number;
  text: string;
  items: BootServiceItem[];
  error?: string;
}

export interface PetViewport {
  panelSide?: "left" | "right";
  area: { x: number; y: number; width: number; height: number };
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface ElectronPetAPI {
  uiLanguage?: "zh" | "en" | "ja" | "ko";
  setUiLanguage?: (lang: "zh" | "en" | "ja" | "ko") => void;
  onUiLanguage?: (fn: (lang: "zh" | "en" | "ja" | "ko") => void) => () => void;
  initialViewport?: PetViewport;
  movePetWindow?: (dx: number, dy: number) => void;
  dropPetWindow?: (dx: number, dy: number) => { dx: number; dy: number; view: PetViewport } | null;
  onViewport?: (cb: (view: PetViewport) => void) => () => void;
  updateBubbleRect?: (rect: HeadRect | null) => void;
  brainMode?: "api" | "agy";
  previewMode?: boolean;
  localPort?: number;
  micAtStart?: boolean;
  selectLive2D?: (folder: boolean) => Promise<string | null>;
  openKeyPage?: (provider: "gemini" | "grok" | "deepseek") => Promise<boolean>;
  // Only where the console gets a native window of its own.
  consoleWindow?: {
    show: (color?: string) => void;
    minimize: () => void;
    close: () => void;
    onFront: (callback: (front: boolean) => void) => () => void;
  };
  setPetAway?: (away: boolean) => void;
  getAgyModelRoot: () => Promise<string>;
  agySend: (text: string) => Promise<{ ok: boolean; cancelled?: boolean; error?: string }>;
  agyCancel: () => Promise<void>;
  onAgyText: (callback: (delta: string) => void) => () => void;
  onAgyStatus: (callback: (status: string) => void) => () => void;
  updateComponentHover: (componentId: string, isHovering: boolean) => void;
  updateModelRect?: (rect: HeadRect | null, mesh?: boolean) => void;
  setOverlayOpen: (open: boolean, mode?: "input" | "panel" | "studio" | "image" | "error", panelReady?: boolean) => void;
  clearHover: () => void;
  setIgnoreMouseEvents: (ignore: boolean) => void;
  showPetContextMenu?: (state: {
    inputOpen: boolean;
    watching: boolean;
    micOn: boolean;
    peekOn: boolean;
    showPill: boolean;
    outfits?: OutfitMenu[];
  }) => void;
  onPetAction?: (cb: (action: string) => void) => () => void;
  onGaze?: (cb: (payload: { x: number; y: number; active: boolean }) => void) => () => void;
  getUiPrefs?: () => Promise<Record<string, unknown>>;
  saveUiPrefs?: (patch: Record<string, unknown>) => void;
  getBootStatus?: () => Promise<BootStatus>;
  onBootStatus?: (cb: (status: BootStatus) => void) => () => void;
  retryBoot?: () => void;
  setWindowPeek?: (enabled: boolean) => Promise<boolean>;
  getPeekWindowId?: (hwnd: string) => Promise<string | null>;
  getScreenSourceId: () => Promise<string | null>;
  quitApp: () => void;
}

declare global {
  interface Window {
    petApi?: ElectronPetAPI;
    PIXI?: unknown;
  }
}
