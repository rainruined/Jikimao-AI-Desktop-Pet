import { useEffect, useRef, useState } from "react";
import { AudioLines, Captions, ChevronRight, Cloud, Headphones, Languages, Loader2, Monitor, Play, Save, Server, Sparkles, Square, RefreshCw } from "lucide-react";
import { resolveBackendUrl } from "../services/config";
import { fetchVoiceSpeakers, setVoiceSpeaker } from "../services/api";
import { isLanguage, language as uiLanguage, t, type UiLanguage } from "../i18n";
import "./VoiceSettings.css";

const engines = {
  bundled: { name: "内置声线", detail: "离线 · 无需密钥", icon: Headphones },
  qwen_design: { name: "Qwen3-TTS", detail: "美式英语 · GPU 离线", icon: Headphones },
  pocket: { name: "Pocket TTS", detail: "美式英语 · 离线", icon: Headphones },
  kokoro: { name: "Kokoro", detail: "英语 · 离线", icon: Headphones },
  japanese: { name: "日语女声包", detail: "同句试听 · 本机", icon: Headphones },
  sovits: { name: "GPT-SoVITS", detail: "日语 / 中文 · 本机", icon: AudioLines },
  voicevox: { name: "VOICEVOX", detail: "日语 · 本机", icon: AudioLines },
  aivis: { name: "AivisSpeech", detail: "日语 · 本机", icon: Sparkles },
  edge: { name: "Edge 在线", detail: "中日英韩 · 联网", icon: Cloud },
  hybrid: { name: "日中混合", detail: "本机 + 在线", icon: Languages },
  local: { name: "自定义服务", detail: "本机接口", icon: Server },
  windows: { name: "Windows", detail: "系统语音", icon: Monitor },
};
const languages = { ja: "日语", zh: "中文", en: "英语", ko: "韩语", multi: "多语言", auto: "日语优先", both: "日中双读" };
type Provider = keyof typeof engines;
type Language = keyof typeof languages;
type Choice = { provider: Provider; cat?: boolean; conversational?: boolean; expressive?: boolean; language: Language; voice: string; speed: number; model: string; port: number };
type Voice = { id: string; label: string; language: Language };
const bundledLanguages = { ja: "日语", en: "美式英语", zh: "普通话" } as const;
type BundledVoice = Voice & { language: keyof typeof bundledLanguages; installed: boolean };
type EnglishVoice = Voice & { language: "en"; installed: boolean };
type EnglishPack = "qwen_design" | "pocket" | "kokoro";
type EnglishBanks = Record<EnglishPack, EnglishVoice[]>;
const emptyEnglish: EnglishBanks = { qwen_design: [], pocket: [], kokoro: [] };
const isEnglishPack = (id?: Provider): id is EnglishPack => id === "qwen_design" || id === "pocket" || id === "kokoro";
const usesEnglishSamples = (id?: Provider) => id === "qwen_design" || id === "pocket";

function replyRows(value: unknown): UiLanguage[] {
  // The original bilingual mode displays Chinese first and Japanese second.
  if (value === "default") return ["zh", "ja"];
  if (isLanguage(value)) return [value];
  if (typeof value !== "string") return [];
  const rows = value.split("-");
  return rows.length === 2 && rows[0] !== rows[1] && rows.every(isLanguage) ? rows : [];
}

function readingOrder(rows: UiLanguage[]) {
  return [...new Set<UiLanguage>([...rows, uiLanguage(), "zh", "ja", "en", "ko"])];
}

function supportsRows(language: Language, rows: UiLanguage[]) {
  if (!rows.length || language === "multi") return true;
  if (language === "auto" || language === "both") return rows.includes("ja") || rows.includes("zh");
  return rows.includes(language);
}

function preferredVoice(voices: Voice[], rows: UiLanguage[]) {
  for (const lang of readingOrder(rows)) {
    const voice = voices.find(v => v.language === lang);
    if (voice) return voice;
  }
}

function sameVoice(a?: Choice, b?: Choice) {
  return !!a && !!b && a.provider === b.provider && a.voice === b.voice && a.language === b.language &&
    a.model === b.model && a.port === b.port && a.speed === b.speed && !!a.cat === !!b.cat &&
    !!a.expressive === !!b.expressive && !!a.conversational === !!b.conversational;
}

function readableVoice(value?: Choice) {
  return !!value && Object.hasOwn(engines, value.provider) && Object.hasOwn(languages, value.language) &&
    typeof value.voice === "string" && Number.isFinite(value.speed) &&
    (value.provider !== "local" || typeof value.model === "string" && Number.isInteger(value.port));
}

function englishVoices(data: unknown, first: string): EnglishVoice[] {
  if (!Array.isArray(data)) return [];
  return [...data].sort((a, b) => Number(b.id === first) - Number(a.id === first));
}

function bundledVoices(data: unknown): BundledVoice[] {
  if (!Array.isArray(data)) return [];
  const seen = new Set<string>();
  return data.filter(v => {
    if (!v || typeof v.id !== "string" || !v.id || seen.has(v.id) ||
        typeof v.label !== "string" || !v.label.trim() || typeof v.installed !== "boolean" ||
        typeof v.language !== "string" || !Object.hasOwn(bundledLanguages, v.language)) return false;
    seen.add(v.id);
    return true;
  });
}

type JapaneseVoice = Voice & { installed: boolean; engine: string; style: string; credit: string };
type SampleLine = "a" | "b";
type VoiceAction = "preview" | "apply" | "captions" | "automatic";
const uncertainSave = "还不能确认声线是否保存成功。请重新读取，核对当前设置。";
const staleVoice = "声线已在别处修改，请重新读取。";
const qwenTimeout = "Qwen3-TTS 等待超时，请检查可用显存后重试。";
const bundledUnavailable = "内置声线暂时无法朗读。请重试，或重新安装完整的 Windows 版。";
const automaticFailed = "未能恢复自动选声，请重试。";

function voiceTimeout(action: VoiceAction, provider: Provider) {
  if (action === "captions" || action === "automatic") return 15_000;
  if (provider === "qwen_design") return 130_000;
  if (action === "preview") return 0; // Other previews can be cancelled in the editor.
  return provider === "aivis" ? 180_000 : 120_000;
}

type PersonalVoice = {
  name: string; detail: string; default: string; labels: Record<string, string>; expressive: boolean;
};
const featured = [
  { name: "コハク", detail: "琥珀 · 软糯" },
  { name: "まお", detail: "Mao · 俏皮" },
];
const tones: Record<string, string> = {
  "ノーマル": "日常", "あまあま": "撒娇", "せつなめ": "伤感", "ねむたい": "困倦",
  "ふつー": "随意", "おちつき": "平静", "からかい": "打趣",
};
// VOICEVOX has no gender field. Curate the pet picker without changing installed models.
const petSpeakers = new Set([
  "猫使ビィ", "猫使アル", "四国めたん", "ずんだもん", "春日部つむぎ", "雨晴はう", "波音リツ",
  "もち子さん", "小夜/SAYO", "冥鳴ひまり", "九州そら", "WhiteCUL", "No.7", "櫻歌ミコ",
  "ナースロボ＿タイプＴ", "後鬼", "春歌ナナ", "あいえるたん", "満別花丸", "琴詠ニア",
  "中国うさぎ", "ぞん子", "ユーレイちゃん", "東北イタコ", "東北ずん子", "東北きりたん",
  "夜語トバリ", "中部つるぎ", "里石ユカ", "Voidoll",
]);
const speaker = (v?: Voice) => v?.label.split(/ · | \(/)[0] ?? "";
const tone = (v: Voice) => v.label.split(" · ")[1] ?? "";
function petOptions(provider: Provider, list: Voice[], personal: PersonalVoice[] = []) {
  if (provider === "aivis") return list.filter(v => featured.some(f => f.name === speaker(v))
    || personal.some(f => f.name === speaker(v) && Object.prototype.hasOwnProperty.call(f.labels, v.id)));
  if (provider === "voicevox" || provider === "hybrid") return list.filter(v => petSpeakers.has(speaker(v)));
  return list;
}

// Localize public catalog labels at render time only. Provider IDs, user profiles,
// sample text and required credits must remain exactly as supplied.
function voiceLabel(label: string, provider: Provider) {
  if (provider === "bundled" && label === "美式 · 娇蛮傲气") return t("娇蛮傲气");
  if (provider === "windows" || provider === "local" || uiLanguage() === "zh") return label;
  if (isEnglishPack(provider) || ["bundled", "edge", "sovits", "japanese"].includes(provider)) return t(label);
  const [name, style] = label.replace(/ \(([^()]*)\)$/, " · $1").split(" · ");
  if (!petSpeakers.has(name) && !featured.some(f => f.name === name)) return label;
  return style ? t(name) + " · " + t(style) : t(name);
}

type VoiceNotice = string | { missingVoice: string; personal: boolean };
function voiceNotice(message: VoiceNotice) {
  if (typeof message !== "string") {
    return t("本机未找到 {0}，请在 AivisSpeech 安装后刷新。",
      message.personal ? message.missingVoice : t(message.missingVoice));
  }
  // Apply errors prepend this prefix to the same provider-specific preview error.
  const prefix = "未更改声线。";
  return message.startsWith(prefix)
    ? t("未更改声线。{0}", t(message.slice(prefix.length))) : t(message);
}

async function check(response: Response, fallback: string) {
  if (response.ok) return response;
  const data = await response.json().catch(() => null);
  throw Error(typeof data?.detail === "string" ? data.detail : fallback);
}

type VoiceProps = {
  base: string; volume: number; expectedRoleId?: string;
  onRoleChanged?: () => void; onOpenLanguage?: () => void;
};

export function VoiceSettings({ base, volume, expectedRoleId, onRoleChanged, onOpenLanguage }: VoiceProps) {
  const url = resolveBackendUrl(base, "/api/jkm/voice");
  const roleQuery = expectedRoleId ? "role_id=" + encodeURIComponent(expectedRoleId) : "";
  const [loadedUrl, setLoadedUrl] = useState("");
  const [roleId, setRoleId] = useState<string>();
  const [roleChanged, setRoleChanged] = useState(false);
  const [saved, setSaved] = useState<Choice>();
  const [canMute, setCanMute] = useState(false);
  const [mutedChoice, setMutedChoice] = useState<Choice>();
  const [choice, setChoice] = useState<Choice>();
  const [original, setOriginal] = useState<Choice>();
  const [voices, setVoices] = useState<Voice[]>([]);
  const [rows, setRows] = useState<UiLanguage[]>([]);
  const [bundled, setBundled] = useState<BundledVoice[]>([]);
  const [builtinDefault, setBuiltinDefault] = useState(false);
  const [automaticVoice, setAutomaticVoice] = useState<Choice>();
  const [sovits, setSovits] = useState<Array<Voice & { installed: boolean }>>([]);
  const [japanese, setJapanese] = useState<JapaneseVoice[]>([]);
  const [english, setEnglish] = useState<EnglishBanks>(emptyEnglish);
  const [englishLine, setEnglishLine] = useState<SampleLine>("a");
  const [sampleLine, setSampleLine] = useState<SampleLine>("a");
  const [showOther, setShowOther] = useState(false);
  const [personal, setPersonal] = useState<PersonalVoice[]>([]);
  const [savedName, setSavedName] = useState("");
  const [revision, setRevision] = useState(0);
  const [retry, setRetry] = useState(0);
  const [legacy, setLegacy] = useState(false);
  const [online, setOnline] = useState<Provider[]>([]);
  const [waiting, setWaiting] = useState(false);
  const [busy, setBusy] = useState<VoiceAction | "reload" | "">("");
  const [notice, setNotice] = useState<VoiceNotice>("");
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  const requested = useRef("");
  const operation = useRef<AbortController | null>(null);
  const keepDraftOnReload = useRef(false);

  function stop() {
    const player = audio.current;
    if (player) {
      player.onended = player.onerror = null;
      player.pause();
      URL.revokeObjectURL(player.src);
      audio.current = null;
    }
    setPlaying(false);
  }
  function cancel() {
    operation.current?.abort();
    operation.current = null;
    setBusy("");
    setNotice("");
    stop();
  }
  const hasRole = expectedRoleId === undefined || (!!expectedRoleId && roleId === expectedRoleId);
  function roleConflict() {
    cancel();
    requested.current = "";
    setRoleChanged(true);
    setLoadedUrl("");
    setRoleId(undefined);
    setChoice(undefined);
    setOriginal(undefined);
    setSaved(undefined);
    setCanMute(false);
    setMutedChoice(undefined);
    setVoices([]);
    setRows([]);
    setBundled([]);
    setBuiltinDefault(false);
    setAutomaticVoice(undefined);
  }
  // Catalogs, previews and saves keep the legacy list, WAV and choice payloads.
  function mismatched(response: Response) {
    return !!expectedRoleId && (response.status === 409 || (response.ok
      && response.headers.get("X-Jikimao-Role-Id") !== encodeURIComponent(expectedRoleId)));
  }

  function resetEditor() {
    setLoadedUrl("");
    setRoleId(undefined);
    if (expectedRoleId !== undefined) setRoleChanged(false);
    setLegacy(false);
    setSaved(undefined);
    setCanMute(false);
    setMutedChoice(undefined);
    setSavedName("");
    setOriginal(undefined);
    setChoice(undefined);
    setNotice("");
    setVoices([]);
    setRows([]);
    setSovits([]);
    setBundled([]);
    setBuiltinDefault(false);
    setAutomaticVoice(undefined);
    setJapanese([]);
    setEnglish(emptyEnglish);
    setEnglishLine("a");
    setPersonal([]);
    setOnline([]);
    setShowOther(false);
    setSampleLine("a");
    setWaiting(false);
    setBusy("");
    requested.current = "";
  }

  useEffect(() => {
    // Rechecking a timed-out write may update the applied voice. Keep the
    // unsaved edits on screen only for an explicit reload of the same role.
    const retain = keepDraftOnReload.current && !!expectedRoleId && roleId === expectedRoleId && loadedUrl === url;
    keepDraftOnReload.current = false;
    if (retain) setBusy("reload");
    else resetEditor();
    if (expectedRoleId === "") return;
    const controller = new AbortController();
    const readFailed = () => {
      if (retain) setBusy("");
      setNotice(retain ? uncertainSave : "无法读取当前声线，请检查本地服务。");
    };
    const deadline = window.setTimeout(() => {
      controller.abort();
      readFailed();
    }, 15_000);
    void (async () => {
      const response = await fetch(url + (roleQuery ? "?" + roleQuery : ""), {
        signal: controller.signal, cache: "no-store", redirect: "error",
      });
      if (controller.signal.aborted) return;
      if (response.status === 404 || response.status === 409) {
        if (expectedRoleId) return roleConflict();
        const old = await fetchVoiceSpeakers(base);
        if (controller.signal.aborted) return;
        setLegacy(true);
        const list = petOptions("voicevox", old.speakers.map((v) => ({ ...v, id: String(v.id), language: "ja" as const })));
        setVoices(list);
        const initial: Choice = { provider: "voicevox", language: "ja", voice: String(old.current), speed: 1, port: 8880, model: "" };
        setChoice(initial);
        setSaved(initial);
        setSavedName(list.find(v => v.id === initial.voice)?.label || "");
        return;
      }
      const data = await (await check(response, "无法读取声线")).json();
      if (controller.signal.aborted) return;
      if (expectedRoleId && data.role_id !== expectedRoleId) return roleConflict();
      if (!readableVoice(data.default) || !readableVoice(data.current)) throw Error();
      setSavedName("");
      setRoleId(data.role_id);
      const reply = replyRows(data.reply_language);
      setRows(reply);
      setOnline(Array.isArray(data.online_providers) ? data.online_providers : []);
      setPersonal(Array.isArray(data.personal_voices) ? data.personal_voices : []);
      const local = Array.isArray(data.sovits_voices) ? data.sovits_voices : [];
      setSovits(local);
      const pack: JapaneseVoice[] = Array.isArray(data.japanese_voices) ? data.japanese_voices : [];
      setJapanese(pack);
      const banks = {
        qwen_design: englishVoices(data.qwen_voices, "wry"),
        pocket: englishVoices(data.pocket_voices, "ivy"),
        kokoro: englishVoices(data.kokoro_voices, "midnight"),
      };
      setEnglish(banks);
      const active = data.current?.provider;
      const included = bundledVoices(data.bundled);
      setBundled(included);
      setBuiltinDefault(data.builtin_default === true && active === "bundled" && data.enabled === true);
      // Only the server knows the default for this character, language and installed pack.
      const automatic: Choice | undefined = data.automatic_voice;
      setAutomaticVoice(expectedRoleId && automatic?.provider === "bundled" && readableVoice(automatic) &&
        supportsRows(automatic.language, reply) && included.some(v => v.installed &&
          v.id === automatic.voice && v.language === automatic.language) ? automatic : undefined);
      if (active === "bundled") {
        setSavedName(included.find(v => v.id === data.current.voice && v.language === data.current.language)?.label ?? "未安装的声线");
      }
      if (isEnglishPack(active)) {
        setSavedName(banks[active].find(v => v.id === data.current.voice)?.label ?? "未安装的声线");
      }
      if (data.current?.provider === "japanese") {
        setSavedName(pack.find(v => v.id === data.current.voice)?.label ?? "未安装的声线");
      }
      if (data.current?.provider === "sovits") {
        setSavedName(local.find((v: Voice) => v.id === data.current.voice)?.label ?? "");
      }
      // The server owns role defaults. A muted or captions-only profile must
      // not trigger a catalog request or a preview on mount.
      const current = data.enabled === false ? undefined : data.current;
      setOriginal(data.default);
      setCanMute(!!expectedRoleId && typeof data.muted === "boolean");
      setMutedChoice(data.enabled === false && data.muted === true ? data.current : undefined);
      if (!retain) setChoice(current);
      setSaved(current);
      setLoadedUrl(url);
      setNotice("");
      setBusy("");
    })().catch(() => { if (!controller.signal.aborted) readFailed(); })
      .finally(() => window.clearTimeout(deadline));
    return () => {
      window.clearTimeout(deadline);
      controller.abort();
      operation.current?.abort();
      operation.current = null;
      stop();
    };
  }, [base, url, retry, expectedRoleId]);

  const provider = choice?.provider;
  const language = choice?.language;
  // Fetch the whole Windows or Edge catalog only after that provider is selected.
  // Changing a language then needs no new probe and cannot race the preview.
  const filter = provider === "edge" || provider === "windows" || provider === "bundled"
    ? "all" : provider === "hybrid" ? "ja" : language;
  useEffect(() => {
    if (!hasRole || !provider || legacy || loadedUrl !== url) return;
    setVoices([]);
    setNotice("");
    if (provider === "bundled") {
      setWaiting(false);
      setVoices(bundled.filter(v => v.installed));
      return;
    }
    if (isEnglishPack(provider)) {
      setWaiting(false);
      setVoices(english[provider].filter(v => v.installed));
      return;
    }
    if (provider === "japanese") {
      setWaiting(false);
      setVoices(japanese.filter(v => v.installed));
      return;
    }
    if (provider === "sovits") {
      setWaiting(false);
      setVoices(sovits.filter(v => v.installed));
      return;
    }
    setWaiting(provider !== "local");
    if (provider === "local") return;
    const controller = new AbortController();
    // Aivis can spend up to 90 seconds starting its local worker on first use.
    const deadline = window.setTimeout(() => {
      controller.abort();
      requested.current = "";
      setWaiting(false);
      setNotice("无法读取音色，请刷新。");
    }, provider === "aivis" ? 100_000 : 20_000);
    void fetch(url + "/catalog?provider=" + provider + (roleQuery ? "&" + roleQuery : ""),
      { signal: controller.signal, cache: "no-store", redirect: "error" })
      .then(async response => {
        if (controller.signal.aborted) return;
        if (mismatched(response)) return roleConflict();
        const data: Voice[] = await (await check(response, "无法读取音色，请刷新。")).json();
        if (controller.signal.aborted) return;
        if (!Array.isArray(data) || data.some(v => !v || typeof v.id !== "string" || typeof v.label !== "string"))
          throw Error("无法读取音色，请刷新。");
        const list = petOptions(provider, data.filter(v => provider === "edge" ||
          (provider === "windows" ? isLanguage(v.language) : v.language === filter)), personal);
        setVoices(list);
        const first = filter === "all" ? preferredVoice(list, rows) ?? list[0] : list[0];
        setChoice(c => {
          if (!c || c.provider !== provider || !first || list.some(v => v.id === c.voice)) return c;
          // Keep a missing installed voice identifiable. Never silently replace
          // the user's current choice after a refresh or a language-pack change.
          if (c.voice && (provider === "windows" || sameVoice(c, saved) || sameVoice(c, mutedChoice))) return c;
          return { ...c, conversational: false, expressive: false, voice: first.id,
            language: filter === "all" ? first.language : c.language };
        });
        if (saved?.provider === provider) {
          const current = data.find(v => v.id === saved.voice);
          if (current) setSavedName(current.label);
        }
        if (provider === "aivis" && requested.current) {
          audition(requested.current, list);
        } else if (!list.length && provider !== "windows") {
          setNotice(provider === "aivis" ? "未找到推荐的日语女声，请安装后刷新。" : "没有找到该语言的可用声线。");
        }
      })
      .catch(e => {
        if (controller.signal.aborted) return;
        // A later refresh must not play a sample requested before a failed lookup.
        if (provider === "aivis") requested.current = "";
        setNotice(e instanceof TypeError ? "无法连接桌宠语音服务。" : e.message);
      }).finally(() => {
        window.clearTimeout(deadline);
        if (!controller.signal.aborted) setWaiting(false);
      });
    return () => { window.clearTimeout(deadline); controller.abort(); };
  }, [url, loadedUrl, provider, filter, revision, legacy, personal, sovits, japanese, english, bundled, expectedRoleId, hasRole, rows]);

  function restoreDraft(value?: Choice) {
    stop();
    requested.current = "";
    setNotice("");
    setShowOther(false);
    if (!value) setWaiting(false);
    if (!value || value.provider !== provider) setVoices([]);
    setChoice(value);
  }
  function edit(patch: Partial<Choice>) {
    stop();
    setRoleChanged(false);
    setNotice("");
    setChoice(c => {
      const draft = c ?? original;
      if (!draft) return c;
      const next = { ...draft, ...patch };
      if (next.provider !== "voicevox") next.conversational = false;
      if (next.provider !== "aivis") next.expressive = next.cat = false;
      return next;
    });
  }
  function selectProvider(next: Provider) {
    if (next !== "aivis") requested.current = "";
    if (next === provider) return;
    setShowOther(false);
    if (next === saved?.provider) return edit(saved);
    if (next === mutedChoice?.provider) return edit(mutedChoice);
    if (isEnglishPack(next)) {
      const preset = english[next].find(v => v.installed);
      if (preset) edit({ provider: next, voice: preset.id, language: "en", cat: false, speed: 1, model: "", port: 8880 });
      return;
    }
    if (next === "bundled" || next === "japanese" || next === "sovits") {
      const local = (next === "bundled" ? bundled : next === "japanese" ? japanese : sovits).filter(v => v.installed);
      const preset = preferredVoice(local, rows) ?? local[0];
      if (preset) edit({ provider: next, voice: preset.id, language: preset.language, cat: false, speed: 1, model: "", port: 8880 });
      return;
    }
    if (next === "voicevox" && original) return edit(original);
    if (next === "hybrid" && original) return edit({ ...original, provider: next, language: "auto" });
    edit({ provider: next, cat: false, language: next === "aivis" ? "ja" : rows[0] ?? uiLanguage(), speed: 1,
      voice: "", port: 8880, model: "" });
  }

  function audition(name: string, list: Voice[]) {
    requested.current = "";
    const group = list.filter(v => speaker(v) === name);
    const profile = personal.find(p => p.name === name);
    const voice = group.find(v => v.id === profile?.default) ?? group.find(v => tone(v) === "ノーマル") ?? group[0];
    if (!voice || !choice) {
      setNotice({ missingVoice: name, personal: !!profile });
      return;
    }
    playVoice(voice, !!profile?.expressive);
  }

  function selectJapanese(id: string) {
    if (!japanese.some(v => v.installed && v.id === id)) return;
    requested.current = "";
    setShowOther(false);
    edit({
      provider: "japanese", voice: id, language: "ja", speed: choice?.provider === "japanese" ? choice.speed : 1,
      cat: false, expressive: false, conversational: false, port: 8880, model: "",
    });
  }

  function previewLocal(voice: Voice, engine: "bundled" | "sovits" | EnglishPack = "sovits") {
    if (!choice) return;
    const current = choice.provider === engine && choice.voice === voice.id;
    if (current && playing) return stop();
    requested.current = "";
    if (choice.provider !== engine && isEnglishPack(engine)) setShowOther(false);
    const keepSpeed = choice.provider === engine || usesEnglishSamples(engine)
      || (engine === "kokoro" && usesEnglishSamples(choice.provider));
    const next: Choice = current ? choice : {
      provider: engine, voice: voice.id, language: voice.language,
      speed: keepSpeed ? choice.speed : 1, model: "", port: 8880,
      conversational: false, cat: false, expressive: false,
    };
    edit(next);
    void submit("preview", next);
  }

  function playVoice(voice: Voice, expressive = false) {
    if (!choice) return;
    if (voice.id === choice.voice && !!choice.expressive === expressive && playing) return stop();
    const next = { ...choice, language: voice.language, voice: voice.id, expressive };
    edit(next);
    void submit("preview", next);
  }

  async function submit(action: VoiceAction, selected = choice,
    line: SampleLine = usesEnglishSamples(selected?.provider) ? englishLine : sampleLine) {
    if (!hasRole || !selected || operation.current) return;
    const preview = action === "preview";
    const captions = action === "captions";
    const automatic = action === "automatic";
    if (captions && (!canMute || !roleId || legacy || !sameVoice(selected, saved))) return;
    if (automatic && (builtinDefault || !expectedRoleId || !roleId || legacy || !sameVoice(selected, automaticVoice))) return;
    setRoleChanged(false);
    stop();
    if (preview && volume <= 0) {
      setNotice("桌宠音量为零，请先在设置里调高语音音量。");
      return;
    }
    const controller = new AbortController();
    const signal = controller.signal;
    operation.current = controller;
    // The panel blocks navigation during a write. Never leave it stuck when a
    // local engine stops responding. An aborted POST may still have committed.
    const timeout = voiceTimeout(action, selected.provider);
    const timeoutMessage = !captions && selected.provider === "qwen_design" ? qwenTimeout : uncertainSave;
    const deadline = timeout ? window.setTimeout(() => {
      if (operation.current !== controller) return;
      cancel();
      setNotice(timeoutMessage);
    }, timeout) : undefined;
    if (deadline !== undefined) signal.addEventListener("abort", () => window.clearTimeout(deadline), { once: true });
    setBusy(action);
    setNotice("");
    const fallback = preview ? "试听失败，请检查语音服务。" : captions ? "未能保存字幕设置。" : "未能应用，原声线保持不变。";
    try {
      if (legacy) {
        await setVoiceSpeaker(base, Number(selected.voice));
      } else {
        const params = [];
        if (preview && (selected.provider === "japanese" || usesEnglishSamples(selected.provider))) params.push("line=" + line);
        if (roleId) params.push("role_id=" + encodeURIComponent(roleId));
        const target = url + (action === "apply" ? "" : "/" + action) + (params.length ? "?" + params.join("&") : "");
        const response = await fetch(target, {
          method: "POST", signal, redirect: "error",
          ...(!automatic && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(selected) }),
        });
        if (signal.aborted) return;
        if (mismatched(response)) {
          roleConflict();
          onRoleChanged?.();
          return;
        }
        if (response.status === 409 && roleId) {
          setRoleChanged(true);
          setRetry(n => n + 1);
          return;
        }
        if (automatic) {
          const result = await response.json().catch(() => null);
          if (signal.aborted) return;
          if (response.status === 412) {
            // This language no longer has an installed default. Recheck the catalog.
            setAutomaticVoice(undefined);
            throw Error(result?.detail === bundledUnavailable ? bundledUnavailable : staleVoice);
          }
          if (!response.ok) throw Error(result?.detail === bundledUnavailable ? bundledUnavailable : automaticFailed);
          if (result?.enabled !== true || result.muted !== false || result.builtin_default !== true ||
              !sameVoice(result.current, selected)) throw Error(uncertainSave);
          const current: Choice = result.current;
          setSaved(current);
          setSavedName(bundled.find(v => v.id === current.voice)?.label ?? current.voice);
          setMutedChoice(undefined);
          setBuiltinDefault(true);
          setWaiting(false);
          restoreDraft(current);
          return;
        }
        if (response.status === 412) throw Error(staleVoice);
        const res = await check(response, fallback);
        if (captions) {
          const result = await res.json();
          if (signal.aborted) return;
          if (result.enabled !== false || result.muted !== true || !sameVoice(result.current, saved)) throw Error(uncertainSave);
          setMutedChoice(result.current);
          setSaved(undefined);
          setBuiltinDefault(false);
          // Mute the *applied* voice without erasing a different draft.
          if (!hasDraft) restoreDraft();
          return;
        }
        if (preview) {
          const blob = await res.blob();
          if (signal.aborted) return;
          const player = new Audio(URL.createObjectURL(blob));
          audio.current = player;
          player.volume = Math.min(1, Math.max(0, volume));
          player.onended = stop;
          player.onerror = () => { stop(); setNotice("无法播放样音。"); };
          await player.play();
          if (audio.current === player) setPlaying(true);
          return;
        }
        const confirmed = await res.json() as Choice;
        if (!sameVoice(confirmed, selected)) throw Error(uncertainSave);
        selected = confirmed;
      }
      if (signal.aborted) return;
      const id = selected.voice;
      setSaved(selected);
      setBuiltinDefault(false);
      setMutedChoice(undefined);
      setSavedName(voices.find(v => v.id === id)?.label ?? id);
      setNotice(legacy ? "已切换到所选声线。" : !supportsRows(selected.language, rows)
        ? "已保存声线。请在「回复语言」中选择它支持的语言。" : "语音已启用并保存，下一轮对话和触摸会使用新声线。");
    } catch (error) {
      if (signal.aborted) return;
      stop();
      setNotice(error instanceof Error && error.constructor === Error ? error.message : preview ? fallback : uncertainSave);
    } finally {
      if (deadline !== undefined) window.clearTimeout(deadline);
      if (operation.current === controller) {
        operation.current = null;
        setBusy("");
      }
    }
  }

  const shownVoices = provider === "windows" ? voices.filter(v => v.language === language) : voices;
  const windowsLanguages = readingOrder(rows).filter(lang => voices.some(v => v.language === lang));
  const available = choice?.provider === "local"
    ? Boolean(choice.voice.trim() && choice.model.trim() && Number.isInteger(choice.port) && choice.port >= 1024 && choice.port <= 65535)
    : shownVoices.some(v => v.id === choice?.voice && v.language === (provider === "hybrid" ? "ja" : language));

  const selectedJapanese = provider === "japanese" ? japanese.find(v => v.id === choice?.voice) : undefined;
  const selectedSpeaker = provider === "aivis" ? speaker(voices.find(v => v.id === choice?.voice)) : "";
  const selectedProfile = personal.find(p => p.name === selectedSpeaker);
  const savedProfile = saved?.provider === "aivis" ? personal.find(p => Object.prototype.hasOwnProperty.call(p.labels, saved.voice)) : undefined;
  const currentBii = provider === "voicevox" && speaker(voices.find(v => v.id === choice?.voice)) === "猫使ビィ";
  function compareBii(conversational: boolean) {
    if (!choice || !original) return;
    if (currentBii && Boolean(choice.conversational) === conversational && playing) return stop();
    requested.current = "";
    const next: Choice = { ...(currentBii ? choice : original), provider: "voicevox", language: "ja",
      voice: currentBii ? choice.voice : "58", cat: false, expressive: false, conversational };
    edit(next);
    void submit("preview", next);
  }

  function engineButtons(options: Provider[], label: string) {
    const offered = options.filter(k => k !== "japanese" || provider === k || japanese.some(v => v.installed))
        .filter(k => k !== "bundled" || bundled.some(v => v.installed))
        .filter(k => !isEnglishPack(k) || english[k].some(v => v.installed))
        .filter(k => k !== "kokoro" || !usesEnglishSamples(provider) || showOther)
        .filter(k => k !== "sovits" || provider === k || sovits.some(v => v.installed))
        .filter(k => !["edge","hybrid"].includes(k) || online.includes(k));
    if (!offered.length) return null;
    return <div className="voice-group">
      <b>{t(label)}</b>
      <div className="voice-engines" role="group" aria-label={t(label)}>
      {offered.map(k => {
        const item = engines[k];
        return <button type="button" className="voice-engine" key={k} data-provider={k}
          aria-pressed={provider === k} onClick={() => selectProvider(k)}>
          <item.icon size={16}/><span><b>{t(item.name)}</b><small>{t(item.detail)}</small></span>
          {k === (hasBundled ? "bundled" : "windows") && !choice && <ChevronRight size={15}/>}
        </button>;
      })}
      </div>
    </div>;
  }

  function englishPack(engine: EnglishPack) {
    const bank = english[engine];
    if (!choice || (provider !== engine && !bank.some(v => v.installed))) return null;
    const american = usesEnglishSamples(engine);
    const gpu = engine === "qwen_design";
    const ready = bank.some(v => v.id === choice.voice && v.installed);
    return <section className={gpu ? "voice-qwen" : `voice-${engine}`} aria-label={engines[engine].name}>
      {provider !== engine && <div className="voice-title">
        <b>{engines[engine].name}</b>
        <small>{american ? t("美式英语 · 离线 · 同句试听") : t("英语 · 离线 · 同句试听")}</small>
      </div>}
      {gpu && <small className="qwen-requirements">
        {t("首次加载约需 15～40 秒，朗读时占用约 4～5 GB 显存。闲置 1 分钟后释放大部分显存，再次开口需稍等。")}
      </small>}
      <div className="voice-engines" role="group" aria-label={t("离线英语声线")}>
        {bank.map(v => {
          const selected = provider === engine && choice.voice === v.id;
          const label = voiceLabel(v.label, engine);
          // Qwen labels start with a shared accent. Emphasize the distinct delivery.
          const parts = label.split(" · ");
          const [name, detail] = gpu ? parts.reverse() : parts;
          return <button type="button" key={v.id} className="voice-engine voice-feature"
            data-qwen={gpu ? v.id : undefined} data-pocket={engine === "pocket" ? v.id : undefined}
            data-kokoro={engine === "kokoro" ? v.id : undefined}
            aria-label={selected && playing ? t("停止{0}", label) : t("试听{0}", label)}
            aria-pressed={selected} disabled={!v.installed}
            onClick={() => previewLocal(v, engine)}>
            {selected && playing ? <Square size={13}/> : <Play size={13}/>}
            <span><b>{name}</b><small>{v.installed ? detail : t("未安装")}</small></span>
          </button>;
        })}
      </div>
      {provider === engine && <>
        {american && ready && <div className="pocket-lines" role="group" aria-label={t("试听台词")}>
          <small>{t("试听台词")}</small>
          {(["a", "b"] as const).map(line => {
            const active = englishLine === line && playing;
            const name = line === "a" ? t("调侃") : t("关心");
            return <button key={line} type="button" className="voice-engine"
              data-qwen-line={gpu ? line : undefined} data-pocket-line={gpu ? undefined : line}
              aria-pressed={englishLine === line} aria-label={active ? t("停止{0}", name) : t("试听{0}", name)}
              onClick={() => {
                if (active) return stop();
                setEnglishLine(line);
                void submit("preview", choice, line);
              }}>
              {active ? <Square size={13}/> : <Play size={13}/>}
              {name}
            </button>;
          })}
        </div>}
        <small>{t("只朗读英文。双语回复时，英文可以放在任一行。")}</small>
        {!ready && <p role="status">{t("本机声库未安装或运行环境缺失。")}</p>}
        {american && english.kokoro.some(v => v.installed) && <button className="voice-pack-switch" type="button"
          aria-expanded={showOther} onClick={() => setShowOther(v => !v)}>
          {showOther ? t("收起其他声线") : t("切换到其他声线")}
        </button>}
      </>}
    </section>;
  }

  if (!hasRole) return <section className="panel-card voice-settings">
    <p role="status">{roleChanged ? t("当前角色已切换，请重新选择声线。")
      : notice ? voiceNotice(notice) : t("正在读取声线…")}</p>
    {expectedRoleId && (roleChanged || notice) && <button type="button" className="ghost-btn"
      onClick={() => setRetry(r => r + 1)}>{t("重新读取")}</button>}
  </section>;
  const englishSelected = isEnglishPack(provider);
  const hasBundled = bundled.some(v => v.installed);
  const missingBundled = saved?.provider === "bundled" &&
    !bundled.some(v => v.id === saved.voice && v.language === saved.language && v.installed);
  const savedMismatch = !!saved && !supportsRows(saved.language, rows);
  const savedSource = saved ? t(engines[saved.provider].name) : "";
  const replyLabel = rows.map(row => t(languages[row])).join(" + ");
  const changed = !!choice && !sameVoice(choice, saved);
  // An empty picker (e.g. Windows with no installed voices) has nothing to lose.
  const hasDraft = changed && !!choice && Boolean(choice.voice || choice.model || choice.speed !== 1 ||
    choice.port !== 8880 || saved?.provider === choice.provider);
  const writing = busy === "apply" || busy === "captions" || busy === "automatic";
  const canRestore = !!automaticVoice && !builtinDefault && loadedUrl === url && !legacy;
  const reloadButton = (notice === staleVoice || notice === uncertainSave || notice === qwenTimeout || notice === bundledUnavailable) &&
    <button type="button" className="voice-refresh" data-refresh-settings disabled={!!busy}
      onClick={() => { keepDraftOnReload.current = hasDraft; setRetry(n => n+1); }}>
      <RefreshCw size={13}/>{t(busy === "reload" ? "读取中" : "重新读取")}</button>;
  const emptyWindows = provider === "windows" && !waiting && !voices.length && !notice;
  const missingWindows = provider === "windows" && !waiting && !!choice?.voice && !available && voices.length > 0;
  const comparePacks = (["qwen_design", "pocket"] as const)
    .filter(pack => pack !== provider && english[pack].some(v => v.installed));
  const moreSources = !provider || ["edge", "hybrid", "local", "voicevox", "aivis"].includes(provider);
  const voiceLanguage = language === "auto" || language === "both" ? t("中文或日语") : language ? t(languages[language]) : "";
  return <section className="panel-card voice-settings" data-voice-role={roleId}
    data-unsaved={hasDraft} data-writing={writing} aria-busy={writing || busy === "reload"}>
    <div className="voice-current">
      <span className="voice-symbol">{saved ? <Headphones size={21}/> : <Captions size={21}/>}</span>
      <div className="voice-active" aria-live="polite">{saved ? <>
        <small>{missingBundled ? t("内置声线不可用") : savedMismatch
          ? t("仅字幕 · {0} · {1}", savedSource, t(languages[saved.language]))
          : builtinDefault ? t("角色默认 · 内置声线 · {0}", t(languages[saved.language]))
          : t(roleId ? "当前角色已启用 · {0} · {1}" : "已启用 · {0} · {1}", savedSource, t(languages[saved.language]))}</small>
        <b>{savedProfile ? savedProfile.name + " · " + (saved.expressive ? t("跟随语境") : savedProfile.labels[saved.voice])
          : savedName ? voiceLabel(savedName, saved.provider) : saved.provider === "windows" ? t("系统语音") : saved.voice}
          {saved.cat && " · " + t("猫系")}{saved.conversational && " · " + t("自然对话")}</b>
      </> : original ? <>
        <small>{mutedChoice ? t("已保留上次的声线和语速") : t("当前角色 · 尚未启用语音")}</small>
        <b>{t("仅字幕")}</b>
      </> : <b>{notice ? t("声线不可用") : t("正在读取声线…")}</b>}</div>
      {replyLabel && (onOpenLanguage ? <button type="button" className="voice-language"
        data-voice-language disabled={!!busy} onClick={() => { stop(); onOpenLanguage(); }}>
        <Languages size={15}/>{t("对话语言 · {0}", replyLabel)}<ChevronRight size={14}/>
      </button> : <small>{t("对话语言 · {0}", replyLabel)}</small>)}
      {canRestore && <button type="button" className="voice-automatic" data-automatic-voice
        disabled={!!busy} onClick={() => void submit("automatic", automaticVoice)}>
        {busy === "automatic" ? <Loader2 size={15} className="cs-spin"/> : <RefreshCw size={15}/>}{t("恢复自动选声")}
      </button>}
      {saved && canMute && <button type="button" className="voice-silence" data-captions-only
        disabled={!!busy} onClick={() => void submit("captions", saved)}>
        {busy === "captions" ? <Loader2 size={15}/> : <Captions size={15}/>}{t("只看字幕")}
      </button>}
    </div>
    {roleChanged && <p role="status">{t("当前角色已切换，请重新选择声线。")}</p>}
    {mutedChoice && <div className="voice-resume">
      <span>{t("上次使用 {0} · {1}", t(engines[mutedChoice.provider].name), t(languages[mutedChoice.language]))}
        {" · "}{t("语速 {0}×", mutedChoice.speed.toFixed(2))}</span>
      {sameVoice(choice, mutedChoice) ? <small>{t("点「应用声线」恢复朗读。")}</small> :
        <button type="button" className="voice-pack-switch" data-restore-voice
          disabled={!!busy} onClick={() => restoreDraft(mutedChoice)}>{t("载入上次声线")}</button>}
    </div>}
    {original && !choice && !mutedChoice && !hasBundled && <div className="voice-welcome">
      <b>{t("先试试 Windows 系统语音")}</b>
      <p>{t("选择 Windows 查看已安装的语音包，无需密钥。试听满意后，点「应用声线」让当前角色开口。")}</p>
    </div>}
    {original && !choice && !mutedChoice && hasBundled && <div className="voice-welcome">
      <p>{bundled.some(v => v.installed && supportsRows(v.language, rows))
        ? t("选择「内置声线」即可试听。双语回复时，可以选一行来朗读。")
        : t("没有匹配当前回复语言的内置声线。可以查看 Windows 系统语音，或更改回复语言。")}</p>
    </div>}
    <div className={choice && !legacy ? "voice-workbench" : "voice-workbench voice-first"}
      data-resuming={!!mutedChoice} data-bundled-available={hasBundled}>
    {original && !legacy && <fieldset disabled={!!busy} className="voice-library" aria-label={t("选择音源")}>
      {engineButtons(["bundled", "windows", "qwen_design", "pocket", "kokoro", "japanese", "sovits"], "这台电脑上的声音")}
      <details className="voice-more" open={moreSources}>
        <summary>{t("其他音源")}</summary>
        {engineButtons(["edge", "hybrid"], "联网朗读")}
        {engineButtons(["voicevox", "aivis", "local"], "需要本机语音服务")}
      </details>
    </fieldset>}
    {choice && provider && <>
      <div className="voice-stage">
      <div className="voice-stage-heading">
        <b>{t(engines[provider].name)}</b>
        <span data-draft={changed || missingBundled || savedMismatch}>{changed ? t("尚未应用")
          : missingBundled || savedMismatch ? t("仅字幕") : t("正在使用")}</span>
      </div>
      {!legacy && <small>{provider === "bundled"
        ? builtinDefault ? t("默认跟随主语言。点名字试听，点「应用声线」后固定使用所选声音。")
          : t("点名字试听。想换声音，选好后点「应用声线」。")
        : t("试听只播放一句样音。应用后，从下一轮对话开始使用。")}</small>}
      {provider === "bundled" && !bundled.some(v => v.id === choice.voice && v.language === choice.language && v.installed) &&
        <p role="status">{t(bundledUnavailable)}</p>}
      {provider === "bundled" && choice.voice === "qwen_brat" && available && <small className="voice-cpu-note">
        {t("这条内置声线使用 CPU 朗读，无需显卡。")}
        {bundled.some(v => v.id === "af_bella" && v.installed) && <> {t("想更快听到回复，可以试试 Bella。")}</>}
      </small>}
      {!legacy && !emptyWindows && choice.voice && !supportsRows(choice.language, rows) && <p role="status">
        {t("这条声线支持{0}，当前回复为{1}。聊天时只显示字幕。", voiceLanguage, replyLabel)}
      </p>}
      <fieldset disabled={!!busy} className="voice-editor">
        {!legacy ? <>
          {provider === "bundled" && <div className="voice-bundled" aria-label={t("内置声线")} role="group">
            {readingOrder(saved?.provider === "bundled" && isLanguage(saved.language)
              ? [saved.language, ...rows] : rows).map(lang => {
              const group = bundled.filter(v => v.language === lang);
              if (!group.length || lang === "ko") return null;
              const label = t(bundledLanguages[lang]);
              return <div className="voice-bundled-group" key={lang} role="group" aria-label={label}>
                <b>{label}</b>
                <div className="voice-engines">
                  {group.map(v => {
                    const selected = v.id === choice.voice && v.language === choice.language;
                    const listening = selected && playing;
                    const loading = selected && busy === "preview";
                    const name = voiceLabel(v.label, "bundled");
                    return <button className="voice-engine" data-bundled={v.id} type="button" key={v.id}
                      aria-pressed={selected} disabled={!v.installed} onClick={() => previewLocal(v, "bundled")}
                      aria-label={t(listening ? "停止{0}" : "试听{0}", name) + " · " + label}>
                      {loading ? <Loader2 size={14} className="cs-spin"/> : listening ? <Square size={13}/> : <Play size={14}/>}
                      <b>{name}</b>{!v.installed && <small>{t("未安装")}</small>}
                    </button>;
                  })}
                </div>
              </div>;
            })}
          </div>}
          {englishSelected && englishPack(provider)}
          {usesEnglishSamples(provider) && showOther && englishPack("kokoro")}
          {provider !== "bundled" && comparePacks.length > 0 && <details key={provider} className="voice-comparison">
            <summary>{t("比较本机英语声线")}</summary>
            {comparePacks.map(pack => <div key={pack}>{englishPack(pack)}</div>)}
          </details>}
          {provider === "japanese" && <section className="voice-japanese" aria-label={t("日语女声包")}>
            <div className="voice-title">
              <b>{t("日语女声包")}</b>
              <small>{t("{0} 款 · 本机同句试听", japanese.filter(v => v.installed).length)}</small>
            </div>
            <select className="select-input" aria-label={t("日语女声包音色")}
              value={selectedJapanese?.id ?? ""} onChange={e => selectJapanese(e.target.value)}>
              <option value="" disabled>{japanese.length ? t("选一款女声试听") : t("请安装本地声包")}</option>
              {japanese.map(v => <option key={v.id} value={v.id} disabled={!v.installed}>
                {voiceLabel(v.label, "japanese")} · {v.installed ? t(v.style) : t("未安装")}
              </option>)}
            </select>
            {selectedJapanese && <>
              <div className="voice-title"><span>{selectedJapanese.engine}</span><small>{t("保留原音高")}</small></div>
              <div className="voice-engines voice-compare" role="group" aria-label={t("两段日语试听")}>
                {(["a", "b"] as const).map(line => {
                  const active = sampleLine === line && playing;
                  return <button key={line} className="voice-engine" data-japanese-line={line}
                    aria-pressed={active} disabled={!selectedJapanese.installed}
                    onClick={() => {
                      if (active) return stop();
                      setSampleLine(line);
                      void submit("preview", choice, line);
                    }}>
                    {active ? <Square size={13}/> : <Play size={13}/>}
                    <b>{line === "a" ? t("日常对话") : t("撒娇 · にゃ")}</b>
                  </button>;
                })}
              </div>
              <small className="voice-credit">{selectedJapanese.credit}</small>
              {!selectedJapanese.installed && <p role="status">{t("本机声库未安装或运行环境缺失。")}</p>}
            </>}
          </section>}
          {(provider === "voicevox" || provider === "aivis") && <>
          <div className="voice-title"><b>{t("猫使ビィ")}</b><small>{t("同句对比 · VOICEVOX")}</small></div>
          <div className="voice-engines voice-compare" role="group" aria-label={t("猫使ビィ同句对比")}>
            {[false, true].map(natural => {
              const active = currentBii && Boolean(choice.conversational) === natural;
              return <button key={String(natural)} data-bii={natural ? "natural" : "original"}
                className="voice-engine" aria-pressed={active} disabled={waiting || !original}
                onClick={() => compareBii(natural)}>
                {active && playing ? <Square size={13}/> : <Play size={13}/>}
                <b>{natural ? t("自然对话") : t("原声")}</b>
              </button>;
            })}
          </div>
          <div className="voice-title"><b>{t("其他日语女声")}</b><small>{t("点按试听 · AivisSpeech")}</small></div>
          <div className="voice-engines voice-featured">
            {[...personal, ...featured].map(f => {
              const chosen = selectedSpeaker === f.name;
              return <button key={f.name} className="voice-engine voice-feature" data-singer={f.name}
                aria-pressed={chosen} disabled={provider === "aivis" && waiting} onClick={() => {
                  if (provider === "aivis" && voices.length) {
                    if (chosen && playing) return stop();
                    return audition(f.name, voices);
                  }
                  requested.current = f.name;
                  if (provider === "aivis") setRevision(r => r+1);
                  else selectProvider("aivis");
                }}>
                {chosen && playing ? <Square size={14}/> : <Play size={14}/>}
                <span><b>{"labels" in f ? f.name : t(f.name)}</b><small>{"labels" in f ? f.detail : t(f.detail)}</small></span>
              </button>;
            })}
          </div>
          </>}
          {provider === "sovits" && <>
            <div className="voice-title"><b>GPT-SoVITS</b><small>{t("本机合成 · 点选试听")}</small></div>
            <div className="voice-engines voice-featured" role="group" aria-label={t("本机 GPT-SoVITS 声线")}>
              {sovits.map(v => {
                const picked = provider === "sovits" && choice.voice === v.id;
                return <button key={v.id} className="voice-engine voice-feature" data-sovits={v.id}
                  aria-pressed={picked} disabled={!v.installed}
                  title={v.installed ? voiceLabel(v.label, "sovits") : t("未安装声库，请参阅本地语音配置说明")}
                  onClick={() => previewLocal(v)}>
                  {picked && playing ? <Square size={14}/> : <Play size={14}/>}
                  <span><b>{voiceLabel(v.label, "sovits").split(" · ")[0]}</b>
                    <small>{t(languages[v.language])} · {v.installed ? t("离线") : t("未安装")}</small></span>
                </button>;
              })}
            </div>
            {sovits.some(v => !v.installed) && <small>{t("声库需单独安装，详见项目文档「本地声线」。")}</small>}
          </>}
        </> : <p>{t("当前后端仅提供 VOICEVOX，使用新版 API 桌面入口可选择其他音源。")}</p>}
        {provider === "edge" && <p>{t("点音色试听。试听和应用时仅向微软发送固定问候，应用后会发送朗读文本，包括触摸台词。")}</p>}
        {provider === "hybrid" && <p>{t("日语用本机 VOICEVOX。中文由 Edge 晓伊联网朗读，试听和应用时向微软发送固定中文问候，应用后发送朗读的中文行。")}</p>}
        {emptyWindows && <p role="status">{t("找不到可用的系统音色。可以继续看字幕，或在 Windows 语音设置中添加中文、日语、英语或韩语的微软女声后刷新。")}</p>}
        {missingWindows && <p role="status">{t("上次选择的系统音色已不可用。请重新选择，或安装原来的语音包后刷新。")}</p>}
        {provider === "windows" && !emptyWindows && !missingWindows && <p>{t("这里只列出已安装的微软本机女声，优先匹配角色的对话语言。")}</p>}
        {provider === "bundled" || provider === "japanese" || englishSelected ? null : provider === "sovits" ? <div className="voice-title">
          <b>{voiceLabel(sovits.find(v => v.id === choice.voice)?.label ?? choice.voice, "sovits")}</b>
          <small>{t("只朗读{0} · 应用后生效", t(languages[choice.language]))}</small>
        </div> : <>
        <div className="voice-title"><b>{provider === "local" ? t("本机接口") : selectedSpeaker ? t("{0} · 语气", selectedProfile ? selectedSpeaker : t(selectedSpeaker)) : t("音色")}</b>
          {(["hybrid","local"].includes(provider) || provider === "windows" && windowsLanguages.length > 0) &&
            <select className="select-input" aria-label={t("朗读语言")}
            value={language} onChange={e => {
              const lang = e.target.value as Language;
              if (provider !== "windows") return edit({ language: lang });
              const voice = voices.find(v => v.language === lang);
              if (voice) edit({ language: lang, voice: voice.id });
            }}>
            {provider === "hybrid" ? <>
              <option value="auto">{t("日语优先")}</option><option value="both">{t("日中双读")}</option>
            </> : provider === "windows" ? <>
              {!windowsLanguages.some(lang => lang === language) && <option value={language} disabled>{t("选择朗读语言")}</option>}
              {windowsLanguages.map(lang => <option key={lang} value={lang}>{t(languages[lang])}</option>)}
            </> : readingOrder(rows).map(lang =>
              <option key={lang} value={lang}>{t(languages[lang])}</option>)}
          </select>}
          {!legacy && provider !== "local" && <button className="voice-refresh" aria-label={t("刷新音色")} disabled={waiting}
            onClick={() => { stop(); setRevision(r => r+1); }}><RefreshCw size={12}/>{waiting ? t("读取中") : t("刷新")}</button>}
        </div>
        {provider === "local" ? <>
          <div className="voice-source">
            <label className="field-row">{t("模型")}<input placeholder={t("服务提供的模型名称")} value={choice.model} onChange={e => edit({model:e.target.value})}/></label>
            <label className="field-row">{t("端口")}<input type="number" min={1024} max={65535} value={choice.port || ""}
              onChange={e => edit({port:Number(e.target.value)})}/></label>
          </div>
          <label className="field-row">{t("音色 ID")}<input placeholder={t("服务提供的音色 ID")} value={choice.voice} onChange={e => edit({voice:e.target.value})}/></label>
          <p>{t("需先启动可信的本机服务。朗读文本会发往 127.0.0.1 的 /v1/audio/speech，服务需返回 WAV。")}</p>
        </> : selectedSpeaker ? <div className="voice-tones" role="group" aria-label={t("语气")}>
          {selectedProfile?.expressive && <button className="voice-engine voice-follow" data-follow-tone
            aria-pressed={!!choice.expressive} onClick={() => audition(selectedSpeaker, voices)}>
            {choice.expressive && playing ? <Square size={12}/> : <Sparkles size={12}/>}
            <b>{t("跟随语境")}</b><small>{t("结合台词、表情与触摸")}</small>
          </button>}
          {voices.filter(v => speaker(v) === selectedSpeaker).map(v => (
            <button key={v.id} className="voice-engine" data-tone={tone(v)} aria-pressed={!choice.expressive && v.id === choice.voice}
              onClick={() => playVoice(v)} title={selectedProfile ? v.label : voiceLabel(v.label, "aivis")}>
              {!choice.expressive && v.id === choice.voice && playing ? <Square size={11}/> : <Play size={11}/>}
              {selectedProfile?.labels[v.id] ?? t(tones[tone(v)] ?? tone(v))}
            </button>
          ))}
        </div> : provider === "edge" ? <div className="voice-presets" role="group" aria-label={t("在线音色")}>
          {voices.map(v => {
            const chosen = v.id === choice.voice;
            const label = voiceLabel(v.label, "edge");
            return <button className="voice-preset" data-voice={v.id} key={v.id} aria-pressed={chosen}
              aria-label={chosen && playing ? t("停止{0}", label) : t("试听{0}", label)} title={label} onClick={() => {
                if (chosen && playing) return stop();
                const next = { ...choice, language: v.language, voice: v.id };
                edit(next);
                void submit("preview", next);
              }}>
              {chosen && playing ? <Square size={12}/> : <Play size={12}/>}
              <b>{label.split(" · ")[0]}</b><small>{t(languages[v.language])}</small>
            </button>;
          })}
        </div> : <select className="select-input" aria-label={t("声线")} value={available ? choice.voice : ""} disabled={waiting || !shownVoices.length}
          onChange={e => {
            const voice = e.target.value;
            const keepDelivery = speaker(shownVoices.find(v => v.id === voice)) === "猫使ビィ";
            edit({voice, conversational: keepDelivery && !!choice.conversational});
          }}>
          {!available && <option value="" disabled>{waiting ? t("正在获取声线…") :
            shownVoices.length ? t("请选择音色") : t("暂无可用声线")}</option>}
          {shownVoices.map(v => <option key={v.id} value={v.id}>{voiceLabel(v.label, provider)}</option>)}
        </select>}
        </>}
        {selectedSpeaker && <div className="voice-delivery">
          <button className="voice-engine" data-cat-mode aria-pressed={!!choice.cat}
            onClick={() => {
              const next = { ...choice, cat: !choice.cat };
              edit(next);
              void submit("preview", next);
            }}>
            <Sparkles size={13}/>{t("猫系语调")}<span>{choice.cat ? t("开") : t("关")}</span>
          </button>
          <small>{t("轻抬音高，增加节奏变化")}</small>
        </div>}
        {!legacy && !emptyWindows && <label className="slider-row"><span>{t("语速 {0}×", choice.speed.toFixed(2))}</span>
          <input type="range" min={0.7} max={1.4} step={0.05} value={choice.speed}
            onChange={e => edit({speed:Number(e.target.value)})}/></label>}
      </fieldset>
      <div className="voice-controls">
        {!legacy && (provider !== "japanese" || playing || busy === "preview") && <button className="ghost-btn" disabled={(!available || waiting || !!busy) && busy !== "preview"}
          onClick={() => busy === "preview" ? cancel() : playing ? stop() : void submit("preview")}>
          {busy === "preview" ? <><Loader2 size={13}/>{t("取消")}</> : playing ? <><Square size={12}/>{t("停止")}</> : <><Play size={12}/>{t("试听")}</>}
        </button>}
        <button className="primary-btn voice-apply" disabled={!available || waiting || !!busy} onClick={() => void submit("apply")}>
          <Save size={13}/>{busy === "apply" ? t("验证中…") : t("应用声线")}</button>
        {changed && <button type="button" className="voice-reset" disabled={!!busy}
          onClick={() => restoreDraft(saved)}>{t("撤销选择")}</button>}
        {original && provider === "voicevox" && !sameVoice(choice, original) &&
          <button type="button" className="voice-reset" disabled={!!busy}
            onClick={() => restoreDraft(original)}>{t("载入 VOICEVOX 默认值")}</button>}
      </div>
      {(busy === "apply" || busy === "preview") && (englishSelected || provider === "sovits" || provider === "aivis" || provider === "japanese") &&
        <p role="status">{t("正在准备本机语音，首次加载可能需要几十秒。")}</p>}
      {notice && <p role="status">{voiceNotice(notice)}</p>}
      {reloadButton}
      </div>
    </>}
    </div>
    {!choice && notice && <><p role="status">{voiceNotice(notice)}</p>{reloadButton}</>}
    {!choice && !original && notice && <button className="ghost-btn" onClick={() => setRetry(r => r+1)}>{t("重试")}</button>}
  </section>;
}
