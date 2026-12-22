"""Local examples before a desktop chat model is set up."""
import unicodedata

from .conversation_language import language_pair


# Whole utterances only. Never treat “hello, open …” as a successful action.
_PHRASES = {
    "hello": (
        "你好", "你好呀", "你好啊", "您好", "嗨", "哈喽", "早安", "早上好", "晚上好", "我回来了",
        "hi", "hello", "hey", "hi there", "good morning", "good evening",
        "こんにちは", "おはよう", "おはようございます", "こんばんは", "ただいま", "やっほー",
        "안녕", "안녕하세요", "반가워", "반가워요", "좋은 아침",
    ),
    "bye": (
        "再见", "拜拜", "回头见", "晚安", "明天见", "bye", "goodbye", "see you", "good night", "goodnight",
        "またね", "じゃあね", "さようなら", "おやすみ", "おやすみなさい", "잘 가", "잘 자", "또 봐", "안녕히 계세요",
    ),
    "cheer": (
        "给我打打气", "给我打气", "给我加油", "鼓励我一下", "给我一点鼓励", "帮我加油",
        "cheer me up", "cheer me on", "encourage me", "give me a pep talk",
        "応援して", "応援してね", "元気を出させて", "励まして", "元気をちょうだい",
        "응원해 줘", "응원해줘", "응원해 주세요", "힘을 줘", "힘내라고 해줘",
    ),
    "help": (
        "你能做什么", "你会做什么", "你能干什么", "你会什么", "怎么用", "帮助",
        "what can you do", "how can you help", "help", "何ができる", "何ができるの", "何ができますか",
        "뭐 할 수 있어", "뭘 할 수 있어", "뭘 할 수 있어요", "무엇을 할 수 있나요",
    ),
}
_INTENT = {phrase: intent for intent, phrases in _PHRASES.items() for phrase in phrases}
_REPLIES = {
    "hello": {
        "zh": "你好呀，很高兴见到你！试试对我说「给我打打气」。",
        "ja": "こんにちは、会えてうれしいな！「応援して」って言ってみてね。",
        "en": "Hi! Good to see you. Try saying “Cheer me on!”",
        "ko": "안녕하세요, 만나서 반가워요! “응원해 줘”라고 해 보세요.",
    },
    "bye": {
        "zh": "好呀，回头见！别忘了歇一歇。",
        "ja": "またね！ゆっくり休んでね。",
        "en": "See you soon! Take a little time for yourself.",
        "ko": "또 봐요! 잠깐 쉬는 것도 잊지 마세요.",
    },
    "cheer": {
        "zh": "加油！不用一口气做完，先挑一件小事开始吧。我给你鼓掌！",
        "ja": "一度に全部やらなくていいよ。まずは小さな一歩から。応援してるよ！",
        "en": "You’ve got this! Pick one tiny step to start with. I’m cheering you on.",
        "ko": "한꺼번에 다 하려고 애쓰지 마세요. 작은 것 하나부터 시작해 봐요. 응원할게요!",
    },
    "help": {
        "zh": "本机体验时，你可以问我时间和日期，也可以说「给我打打气」。",
        "ja": "今はローカル体験中。時刻や日付を聞いたり、「応援して」って言ったりしてみてね。",
        "en": "In this local preview, ask me for the time, today’s date, or a pep talk.",
        "ko": "지금은 로컬 체험 중이에요. 시간과 날짜를 묻거나 “응원해 줘”라고 해 보세요.",
    },
    "guide": {
        "zh": "还没连上聊天模型，先问问我时间和日期吧。",
        "ja": "今は時刻や日付なら答えられるよ。",
        "en": "I can tell you the time and date in this local preview.",
        "ko": "지금은 시간과 날짜를 알려 드릴 수 있어요.",
    },
}
_CONNECT = {
    "zh": "想自由聊天，去「设置 & API → 聊天模型」连接模型吧。",
    "ja": "もっと話すには「設定 & API → 会話モデル」で接続してね。",
    "en": " To chat, connect a model in Settings & API → Chat model.",
    "ko": " 대화하려면 설정 및 API → 대화 모델에서 모델을 연결해 주세요.",
}


def preview_reply(text: str, language: str, *, attachment=False) -> tuple[str, str]:
    """Respect explicit voice/subtitle order, even if the example was in another language."""
    sample = unicodedata.normalize("NFKC", text[:128]).casefold()
    words = " ".join(sample.split()).rstrip(" !?.。~")
    kind = "guide" if attachment or len(text) > 128 else _INTENT.get(words, "guide")

    def line(code):
        return _REPLIES[kind][code] + (_CONNECT[code] if kind in ("guide", "help") else "")

    if pair := language_pair(language):
        return line(pair[0]), line(pair[1])
    if language != "default":
        return line(language), ""
    # The legacy default is the Japanese voice with Chinese subtitles.
    # The example's input language must not override this role's preset.
    return line("ja"), line("zh")


def preview_speech(rows: tuple[str, str], voice) -> str:
    """Only a built-in voice may read a matching, fixed example from the captions."""
    choice = getattr(voice, "choice", None)
    if getattr(choice, "provider", None) != "bundled" or getattr(voice, "enabled", False) is not True:
        return ""
    language = getattr(voice, "language", None)
    if language not in ("ja", "en", "zh"):
        return ""
    # A manual voice can match either caption. Only read an actual preset
    # line, never text provided by the user.
    for kind in ("hello", "bye", "cheer"):
        sentence = _REPLIES[kind][language]
        if sentence in rows:
            return sentence
    return ""
