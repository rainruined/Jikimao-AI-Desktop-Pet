import { useEffect, useRef, useState } from "react";
import { AudioLines, Cloud, Headphones, Languages, Loader2, Monitor, Play, Save, Server, Sparkles, Square, RefreshCw } from "lucide-react";
import { resolveBackendUrl } from "../services/config";
import { fetchVoiceSpeakers, setVoiceSpeaker } from "../services/api";
import { language as uiLanguage, t } from "../i18n";
import "./VoiceSettings.css";

const engines = {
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

type JapaneseVoice = Voice & { installed: boolean; engine: string; style: string; credit: string; terms: string };
type SampleLine = "a" | "b";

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
  if (provider === "windows" || provider === "local" || uiLanguage() === "zh") return label;
  if (provider === "edge" || provider === "sovits" || provider === "japanese") return t(label);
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

export function VoiceSettings({ base, volume }: { base: string; volume: number }) {
  const url = resolveBackendUrl(base, "/api/jkm/voice");
  const [loadedUrl, setLoadedUrl] = useState("");
  const [saved, setSaved] = useState<Choice>();
  const [choice, setChoice] = useState<Choice>();
  const [original, setOriginal] = useState<Choice>();
  const [voices, setVoices] = useState<Voice[]>([]);
  const [sovits, setSovits] = useState<Array<Voice & { installed: boolean }>>([]);
  const [japanese, setJapanese] = useState<JapaneseVoice[]>([]);
  const [sampleLine, setSampleLine] = useState<SampleLine>("a");
  const [showOther, setShowOther] = useState(false);
  const [personal, setPersonal] = useState<PersonalVoice[]>([]);
  const [savedName, setSavedName] = useState("");
  const [revision, setRevision] = useState(0);
  const [retry, setRetry] = useState(0);
  const [legacy, setLegacy] = useState(false);
  const [online, setOnline] = useState<Provider[]>([]);
  const [waiting, setWaiting] = useState(false);
  const [busy, setBusy] = useState<"preview" | "apply" | "">("");
  const [notice, setNotice] = useState<VoiceNotice>("");
  const [playing, setPlaying] = useState(false);
  const audio = useRef<HTMLAudioElement | null>(null);
  const requested = useRef("");
  const operation = useRef<AbortController | null>(null);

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

  useEffect(() => {
    const controller = new AbortController();
    setLoadedUrl("");
    setLegacy(false);
    setSaved(undefined);
    setSavedName("");
    setOriginal(undefined);
    setChoice(undefined);
    setNotice("");
    requested.current = "";
    void (async () => {
      const response = await fetch(url, { signal: controller.signal, cache: "no-store" });
      if (response.status === 404 || response.status === 409) {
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
      setOnline(Array.isArray(data.online_providers) ? data.online_providers : []);
      setPersonal(Array.isArray(data.personal_voices) ? data.personal_voices : []);
      const local = Array.isArray(data.sovits_voices) ? data.sovits_voices : [];
      setSovits(local);
      const pack: JapaneseVoice[] = Array.isArray(data.japanese_voices) ? data.japanese_voices : [];
      setJapanese(pack);
      if (data.current?.provider === "japanese") {
        setSavedName(pack.find(v => v.id === data.current.voice)?.label ?? "未安装的声线");
      }
      if (data.current?.provider === "sovits") {
        setSavedName(local.find((v: Voice) => v.id === data.current.voice)?.label ?? "");
      }
      // On first portable launch the default is only a draft. Keeping the
      // picker empty prevents its effect from probing a voice service on mount.
      const current = data.enabled === false ? undefined : data.current;
      setOriginal(data.default);
      setChoice(current);
      setSaved(current);
      setLoadedUrl(url);
    })().catch(() => { if (!controller.signal.aborted) setNotice("无法读取当前声线，请检查本地服务。"); });
    return () => { controller.abort(); operation.current?.abort(); stop(); };
  }, [base, url, retry]);

  const provider = choice?.provider;
  const language = choice?.language;
  // Fetch the full Edge catalog once. Switching languages on a preset card
  // must not race the preview or replace the selected voice with the first one.
  const filter = provider === "edge" ? "all" : provider === "hybrid" ? "ja" : language;
  useEffect(() => {
    if (!provider || legacy || loadedUrl !== url) return;
    setVoices([]);
    setNotice("");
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
    void fetch(url + "/catalog?provider=" + provider, { signal: controller.signal, cache: "no-store" })
      .then(async response => {
        const data: Voice[] = await (await check(response, "无法读取音色，请刷新。")).json();
        if (controller.signal.aborted) return;
        const list = petOptions(provider, data.filter(v => filter === "all" || v.language === filter), personal);
        setVoices(list);
        setChoice(c => c && c.provider === provider && list.length && !list.some(v => v.id === c.voice)
          ? { ...c, conversational: false, expressive: false, voice: list[0].id, language: provider === "edge" ? list[0].language : c.language } : c);
        if (saved?.provider === provider) {
          const current = data.find(v => v.id === saved.voice);
          if (current) setSavedName(current.label);
        }
        if (provider === "aivis" && requested.current) {
          audition(requested.current, list);
        } else if (!list.length) {
          setNotice(provider === "aivis" ? "未找到推荐的日语女声，请安装后刷新。" : "没有找到该语言的可用声线。");
        }
      })
      .catch(e => {
        if (!controller.signal.aborted) setNotice(e instanceof TypeError ? "无法连接桌宠语音服务。" : e.message);
      }).finally(() => { if (!controller.signal.aborted) setWaiting(false); });
    return () => controller.abort();
  }, [url, loadedUrl, provider, filter, revision, legacy, personal, sovits, japanese]);

  function edit(patch: Partial<Choice>) {
    stop();
    setNotice("");
    setChoice(c => {
      const draft = c ?? original;
      if (!draft) return c;
      const next = { ...draft, ...patch };
      if (next.provider !== "voicevox") next.conversational = false;
      if (next.provider !== "aivis") next.expressive = false;
      return next;
    });
  }
  function selectProvider(next: Provider) {
    if (next !== "aivis") requested.current = "";
    if (next === provider) return;
    if (next === saved?.provider) return edit(saved);
    if (next === "japanese" || next === "sovits") {
      const preset = (next === "japanese" ? japanese : sovits).find(v => v.installed);
      if (preset) edit({ provider: next, voice: preset.id, language: preset.language, cat: false, speed: 1 });
      return;
    }
    if (next === "voicevox" && original) return edit(original);
    if (next === "hybrid" && original) return edit({ ...original, provider: next, language: "auto" });
    edit({ provider: next, cat: false, language: next === "aivis" || next === "edge" ? "ja" : "zh", speed: 1,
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

  function previewLocal(voice: Voice) {
    if (!choice) return;
    const current = choice.provider === "sovits" && choice.voice === voice.id;
    if (current && playing) return stop();
    requested.current = "";
    const next: Choice = current ? choice : {
      provider: "sovits", voice: voice.id, language: voice.language, speed: 1, model: "", port: 8880,
      conversational: false, cat: false, expressive: false,
    };
    edit(next);
    void submit(true, next);
  }

  function playVoice(voice: Voice, expressive = false) {
    if (!choice) return;
    if (voice.id === choice.voice && !!choice.expressive === expressive && playing) return stop();
    const next = { ...choice, language: voice.language, voice: voice.id, expressive };
    edit(next);
    void submit(true, next);
  }

  async function submit(preview: boolean, selected = choice, line: SampleLine = sampleLine) {
    if (!selected || operation.current) return;
    stop();
    if (preview && volume <= 0) {
      setNotice("桌宠音量为零，请先在「设置 & API」中调高音量。");
      return;
    }
    const controller = new AbortController();
    const signal = controller.signal;
    operation.current = controller;
    setBusy(preview ? "preview" : "apply");
    setNotice("");
    const fallback = preview ? "试听失败，请检查语音服务。" : "未能应用，原声线保持不变。";
    try {
      if (legacy) {
        await setVoiceSpeaker(base, Number(selected.voice));
      } else {
        const previewPath = selected.provider === "japanese" ? "/preview?line=" + line : "/preview";
        const res = await check(await fetch(url + (preview ? previewPath : ""), {
          method: "POST", signal, headers: { "Content-Type": "application/json" }, body: JSON.stringify(selected),
        }), fallback);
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
        selected = await res.json() as Choice;
      }
      if (signal.aborted) return;
      const id = selected.voice;
      setSaved(selected);
      setSavedName(voices.find(v => v.id === id)?.label ?? id);
      setNotice(legacy ? "已切换到所选声线。" : "语音已启用并保存，下一轮对话和触摸会使用新声线。");
    } catch (error) {
      if (signal.aborted) return;
      stop();
      setNotice(error instanceof Error && error.constructor === Error ? error.message : fallback);
    } finally {
      if (operation.current === controller) {
        operation.current = null;
        setBusy("");
      }
    }
  }

  const available = choice?.provider === "local"
    ? Boolean(choice.voice.trim() && choice.model.trim() && Number.isInteger(choice.port) && choice.port >= 1024 && choice.port <= 65535)
    : voices.some(v => v.id === choice?.voice && (filter === "all" || v.language === filter));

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
    void submit(true, next);
  }

  function engineButtons(primary?: boolean) {
    const initial = primary === undefined;
    const options: Provider[] = initial
      ? ["windows", "voicevox", "japanese", "sovits", "aivis", "local", "edge", "hybrid"]
      : (Object.keys(engines) as Provider[]).filter(k => k !== "sovits" && k !== "japanese" && ["voicevox", "aivis"].includes(k) === primary);
    return <div className="voice-engines" role="group" aria-label={initial ? t("选择音源") : primary ? t("本机日语") : t("其他音源")}>
      {options.filter(k => k !== "japanese" || japanese.some(v => v.installed))
        .filter(k => k !== "sovits" || sovits.some(v => v.installed))
        .filter(k => !["edge","hybrid"].includes(k) || online.includes(k)).map(k => {
        const item = engines[k];
        return <button className="voice-engine" key={k} data-provider={k}
          aria-pressed={provider === k} onClick={() => selectProvider(k)}>
          <item.icon size={16}/><span><b>{t(item.name)}</b><small>{t(item.detail)}</small></span>
        </button>;
      })}
    </div>;
  }

  return <section className="panel-card voice-settings">
    <div className="voice-current">
      <Headphones size={20}/>
      <div>{saved ? <>
        <small>{t("已启用 · {0} · {1}", t(engines[saved.provider].name), t(languages[saved.language]))}</small>
        <b>{savedProfile ? savedProfile.name + " · " + (saved.expressive ? t("跟随语境") : savedProfile.labels[saved.voice])
          : savedName ? voiceLabel(savedName, saved.provider) : saved.voice}{saved.cat && " · " + t("猫系")}{saved.conversational && " · " + t("自然对话")}</b>
      </> : original ? <>
        <small>{t("当前角色 · 尚未启用语音")}</small>
        <b>{t("仅字幕")}</b>
      </> : <b>{notice ? t("声线不可用") : t("正在读取声线…")}</b>}</div>
    </div>
    {original && !saved && <>
      <p>{t("选择音源和音色后，点「应用声线」验证并保存。试听不会开启对话语音。")}</p>
      {!choice && <>
        <div className="voice-title"><b>{t("选择音源")}</b><small>{t("可随时在这里设置")}</small></div>
        {engineButtons()}
        <small>{t("Windows 使用已安装的语音包。选择 VOICEVOX 前，请先启动本机服务。")}</small>
      </>}
    </>}
    {choice && provider && <>
      <small>{t("所选声线不支持当前对话语言时，仅显示字幕。")}</small>
      <fieldset disabled={!!busy}>
        {!legacy ? <>
          {(japanese.length > 0 || provider === "japanese") && <section className="voice-japanese" aria-label={t("日语女声包")}>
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
                      void submit(true, choice, line);
                    }}>
                    {active ? <Square size={13}/> : <Play size={13}/>}
                    <b>{line === "a" ? t("日常对话") : t("撒娇 · にゃ")}</b>
                  </button>;
                })}
              </div>
              <small className="voice-credit">{selectedJapanese.credit}</small>
              <small>{t(selectedJapanese.terms)}</small>
              {!selectedJapanese.installed && <p role="status">{t("本机声库未安装或运行环境缺失。")}</p>}
            </>}
            {provider === "japanese" && <button className="voice-pack-switch" type="button"
              aria-expanded={showOther} onClick={() => setShowOther(v => !v)}>
              {showOther ? t("收起其他声线") : t("切换到其他声线")}
            </button>}
          </section>}
          {(provider !== "japanese" || showOther) && <>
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
          {sovits.length > 0 && <>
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
          {engineButtons(true)}
          <details className="voice-more" open={!["voicevox", "aivis", "sovits", "japanese"].includes(provider)}>
            <summary>{t("其他音源")}</summary>
            {engineButtons(false)}
          </details>
          </>}
        </> : <p>{t("当前后端仅提供 VOICEVOX，使用新版 API 桌面入口可选择其他音源。")}</p>}
        {provider === "edge" && <p>{t("点音色试听。试听和应用时仅向微软发送固定问候，应用后会发送朗读文本，包括触摸台词。")}</p>}
        {provider === "hybrid" && <p>{t("日语用本机 VOICEVOX。中文由 Edge 晓伊联网朗读，试听和应用时向微软发送固定中文问候，应用后发送朗读的中文行。")}</p>}
        {provider === "windows" && <p>{t("这里使用 Windows 系统语音。其他引擎失败时不会自动改用系统声音。")}</p>}
        {provider === "japanese" ? null : provider === "sovits" ? <div className="voice-title">
          <b>{voiceLabel(sovits.find(v => v.id === choice.voice)?.label ?? choice.voice, "sovits")}</b>
          <small>{t("只朗读{0} · 应用后生效", t(languages[choice.language]))}</small>
        </div> : <>
        <div className="voice-title"><b>{provider === "local" ? t("本机接口") : selectedSpeaker ? t("{0} · 语气", selectedProfile ? selectedSpeaker : t(selectedSpeaker)) : t("音色")}</b>
          {["hybrid","local","windows"].includes(provider) && <select className="select-input" aria-label={t("朗读语言")}
            value={language} onChange={e => {
              const lang = e.target.value as Language;
              if (provider === "hybrid") return edit({ language: lang });
              edit({ language: lang, voice: "" });
            }}>
            {provider === "hybrid" ? <>
              <option value="auto">{t("日语优先")}</option><option value="both">{t("日中双读")}</option>
            </> : (["ja", "zh", "en", "ko"] as const).map(lang =>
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
                void submit(true, next);
              }}>
              {chosen && playing ? <Square size={12}/> : <Play size={12}/>}
              <b>{label.split(" · ")[0]}</b><small>{t(languages[v.language])}</small>
            </button>;
          })}
        </div> : <select className="select-input" aria-label={t("声线")} value={choice.voice} disabled={waiting || !voices.length}
          onChange={e => {
            const voice = e.target.value;
            const keepDelivery = speaker(voices.find(v => v.id === voice)) === "猫使ビィ";
            edit({voice, conversational: keepDelivery && !!choice.conversational});
          }}>
          {!voices.length && <option value="">{waiting ? t("正在获取声线…") : t("暂无可用声线")}</option>}
          {voices.map(v => <option key={v.id} value={v.id}>{voiceLabel(v.label, provider)}</option>)}
        </select>}
        </>}
        {selectedSpeaker && <div className="voice-delivery">
          <button className="voice-engine" data-cat-mode aria-pressed={!!choice.cat}
            onClick={() => {
              const next = { ...choice, cat: !choice.cat };
              edit(next);
              void submit(true, next);
            }}>
            <Sparkles size={13}/>{t("猫系语调")}<span>{choice.cat ? t("开") : t("关")}</span>
          </button>
          <small>{t("轻抬音高，增加节奏变化")}</small>
        </div>}
        {!legacy && <label className="slider-row"><span>{t("语速 {0}×", choice.speed.toFixed(2))}</span>
          <input type="range" min={0.7} max={1.4} step={0.05} value={choice.speed}
            onChange={e => edit({speed:Number(e.target.value)})}/></label>}
      </fieldset>
      <div className="voice-controls">
        {!legacy && (provider !== "japanese" || playing || busy === "preview") && <button className="ghost-btn" disabled={(!available || waiting || busy === "apply") && busy !== "preview"}
          onClick={() => busy === "preview" ? cancel() : playing ? stop() : void submit(true)}>
          {busy === "preview" ? <><Loader2 size={13}/>{t("取消")}</> : playing ? <><Square size={12}/>{t("停止")}</> : <><Play size={12}/>{t("试听")}</>}
        </button>}
        <button className="primary-btn voice-apply" disabled={!available || waiting || !!busy} onClick={() => void submit(false)}>
          <Save size={13}/>{busy === "apply" ? t("验证中…") : t("应用声线")}</button>
        {original && <button className="voice-reset" disabled={!!busy} onClick={() => { requested.current = ""; edit(original); }}>{t("恢复默认值")}</button>}
      </div>
    </>}
    {busy && (provider === "sovits" || provider === "aivis" || provider === "japanese") &&
      <p role="status">{t("正在准备本机语音，首次加载可能需要几十秒。")}</p>}
    {notice && <p role="status">{voiceNotice(notice)}</p>}
    {!choice && !original && notice && <button className="ghost-btn" onClick={() => setRetry(r => r+1)}>{t("重试")}</button>}
  </section>;
}
