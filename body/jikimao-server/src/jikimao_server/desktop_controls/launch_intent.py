"""Anchored local launch requests. No filesystem lookup except explicit private speech aliases."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

from .known_folders import folder_key
from .locations import _FILES


_VOICE_FILE = Path(__file__).resolve().parents[3] / "voice_launch.local.json"
_CHAT_GPT = r"(?:(?:chat|聊天|チャット)\s*)?(?:g\s*p\s*t|ジー?ピー?ティー?)"
_SITE_NAMES = (
    r"百度|b站|哔哩哔哩|ビリビリ|びりびり|bilibili|youtube|油管|google|谷歌|github|bangumi|知乎|淘宝|微博|x|twitter|"
    rf"萌娘百科|必应|bing|{_CHAT_GPT}|claude|netflix|豆瓣|小红书|抖音"
)
_WEB = (
    r"网站|网页|官网|网址|搜索|搜一下|主页|首页|页面|链接|站内|浏览器里|搜索结果|ウェブ|ウエブ|サイト|ホームページ|検索|"
    r"\b(?:web|url|page|website|search|site|homepage|online)\b"
)
_SITE = re.compile(rf"(?:{_WEB})|^(?:{_SITE_NAMES})$", re.I)
WEB_TARGET = re.compile(
    rf"{_WEB}|https?://|[a-z0-9-]+\.(?:com|org|net|tv|cn|co|jp|dev|io|ai|app|me|edu|gov|info)(?:/|[\s。？！!? ,，]|$)|"
    rf"(?:打开|启动|开启|进入|开一下|用浏览器打开|\bopen\s+)\s*(?:{_SITE_NAMES})\s*(?:吧|一下|首页)?[?？。!！\s]*$|"
    rf"(?:{_SITE_NAMES})\s*(?:を|は)?\s*(?:[開开]いて|[開开]け(?:て|ますか|ませんか)|ひらいて|あけて)", re.I,
)
_NOT_APP = re.compile(
    r"屏幕|桌面共享|一起看|看番模式|画面|看屏|摄像头|麦克风|网页|网站|文件夹|目录|文件名|打开|启动|关闭|强制|强退|给朋友|发一句|发消息|发给|发送|顺带|帮我发|"
    r"搜(?!狗)|查找|检索|手机上|平板上|前一张|上一张|上一幅|一张图|一张照片|一幅画|"
    r"隐私|密码|密钥|验证码|删除|卸载|重启|关机|管理员|提权|命令行|脚本|运行命令|然后|接着|顺便|并且|或者|以及|"
    r"系统设置|浏览器设置|浏览记录|历史记录|的(?:方法|步骤|教程|设置)|ブラウザー?の設定|閲覧履歴|"
    r"(?:ブラウザー?|chrome|edge|クローム|エッジ)で|"
    r"稍后|等会|以后|明天|昨天|怎么|为什么|如何|上次|之前|刚才|是不是|别|不要|取消|如果|假如|说过|他说|翻译|"
    r"了吗|了没|行不行|能不能|什么意思|什么软件|随便|任意|开一个|玩笑|启动项|的软件|的应用|"
    r"ウェブサイト|ホームページ|しないで|開かない|起動しない|開くな|開かず|開いてない|を開|開けて|救急|緊急|救命|急救|"
    r"\b(?:and|or|then|instead|later|tomorrow|with|if|why|before|after|said|do not|never|screen|"
    r"website|browser tab|command|script|administrator|delete|shutdown|reboot|install|update|uninstall)\b", re.I,
)
_PRONOUN = re.compile(
    r"^(?:它|这个|那个|他|她|之前的|一个|我的|电脑|电脑上|桌面|应用程序|程序|客户端|软件|应用|APP|设置|"
    r"图片|照片|看图|摄像|我的电脑|窗口|视频|音乐|游戏|番剧|播放器|目录|文件|文件管理器|"
    r"it|this|that|an? app|app|application|settings|window|アプリ|それ|これ|あれ|設定)$", re.I,
)
_TITLE = re.compile(r"[\w+][\w .+()（）·-]{0,79}")
_QUOTES = {'"': '"', "'": "'", "“": "”", "「": "」", "『": "』", "《": "》"}
# Drive readings are recognized only immediately before ドライブ.
_JA_DRIVES = {
    "シー": "C", "ディー": "D", "ディ": "D", "デー": "D", "イー": "E",
    "エフ": "F", "ジー": "G", "エイチ": "H", "エッチ": "H", "アイ": "I",
    "ジェイ": "J", "ケー": "K", "エル": "L", "エム": "M", "エヌ": "N",
    "オー": "O", "ピー": "P", "キュー": "Q", "アール": "R", "エス": "S",
    "ティー": "T", "ユー": "U", "ブイ": "V", "ダブリュー": "W",
    "エックス": "X", "ワイ": "Y", "ゼット": "Z", "エー": "A", "ビー": "B",
}
# Parse one complete request. Keep particles inside a name unless they
# introduce the object or a location. ASR often alternates 开 and 開 and
# inserts punctuation between the object marker and the verb.
JA_VERBS = re.compile(
    r"[開开](?:け|いて)|あけ(?:て|ま|られ)|ひら(?:いて|けま)|あけで|打つだよ|上げて|あげて|起動|立ち上げ|立ちあげ"
)
_JA_END = (
    r"(?:ください(?:ませんか|ますか)?|下さい|ちょうだい|(?:ほしい|欲しい)(?:です|んだけど|んですが)?|"
    r"くれ(?:る(?:かな)?|ない(?:かな)?|ます(?:か)?|ませんか|よ)?|"
    r"(?:もら|貰)(?:え(?:る(?:かな)?|ますか|ませんか|ない(?:かな)?)|って(?:も)?(?:いい|良い)(?:ですか|かな)?)|"
    r"(?:いただ|頂)け(?:ますか|ませんか|る(?:かな)?)|お願い(?:します)?|ね|よ|よね)?"
)
_JA_CAN_OPEN = re.compile(r"(?:(?:開け|開けられ|あけられ|あけ|ひらけ)(?:ますか|ませんか)|開けるかな)$")
_JA_LEAD = (
    r"(?P<lead>(?:(?:ちょっと|ねえ|ねぇ|はい|お願い|あの|その|えっと|えーと|じゃあ?|それじゃあ?|では|"
    r"今(?:は|から|すぐ)?|もう一度|もう一回|まず|早く|先に|すぐに)[、,。]?){0,5})"
    r"(?P<mine>(?:私|わたし|僕|ぼく|俺|おれ|自分)の)?"
)
_JA_PC = r"パソコン|コンピューター?|PC|デスクトップ"
_JA_DRIVE = rf"(?:[A-Za-z]|{'|'.join(_JA_DRIVES)})ドライブ"
_JA_DIRECT = r"開けて|開いて|ひらいて|あけて"
_JA_START = r"起動して|立ち上げて|立ちあげて|起動させて"
_JA_OBJECT = (
    r"(?:[、,](?=を|は))?"
    r"(?:のほう)?(?:とか(?:を)?|を|は|っていうのを|の方を)?"
    r"(?:[、,]?(?:ちょっと|今すぐ|もう一度|もう一回|先に|すぐに|まず|なんかい?|一回|とりあえず)){0,2}[、,]?"
)
_JA_ROOT = re.compile(
    _JA_LEAD + rf"(?:(?:パソコン|コンピューター?|PC)の)?(?P<root>{_JA_DRIVE}|デスクトップ)" + _JA_OBJECT
    + rf"(?:{_JA_DIRECT})" + _JA_END, re.I,
)
_JA_OPEN = re.compile(
    _JA_LEAD
    + r"(?P<web>(?:(?:ウェブ|ウエブ|web)?ブラウザー?)で[、,]?)?"
    + rf"(?P<pc>(?:{_JA_PC})(?:上)?(?:の|で|にある|に入っている|に入ってる))?"
    r"(?:(?:あの|その|この|えっと|えーと)[、,]?){0,2}"
    rf"(?:(?P<drive>{_JA_DRIVE})(?:の|にある|内の|に入ってる)?)?"
    r"(?:[、,]?(?:その|あの|この|えーと|えっと)(?:アプリの)?[、,]?){0,2}"
    r"(?P<label>[\w+「『“][-+.\w・「」『』“”]{0,79}?)"
    r"(?:の?(?P<kind>フォルダー?|ディレクトリー?|ファイル|アプリ(?:ケーション)?|ソフト|クライアント|ショートカット))?"
    + _JA_OBJECT + r"(?:探して(?:から)?)?"
    + rf"(?P<verb>{_JA_DIRECT}|{_JA_START}|あけで|打つだよ|上げて|あげて)" + _JA_END, re.I,
)
# A separately spoken target may follow the request. Require an explicit
# desktop or drive here so the following sentence cannot become an app name.
_JA_INVERTED = re.compile(
    _JA_LEAD + rf"(?P<open>(?:{_JA_DIRECT}){_JA_END}|開け(?:ますか|ませんか))"
    rf"[、,?。!]+(?P<target>(?:その|あの|この)?(?:{_JA_DRIVE}|デスクトップ)(?:の|にある|内の)?[\w・「」.ー]{{0,80}}?)"
    r"(?:を|です)?", re.I,
)
_JA_DISCUSS = re.compile(
    r"^(?:なぜ|なんで|どうして|どうやって|いつ|もし|例えば|たとえば|昨日|さっき|前に|まだ|"
    r"誰か|それとも|明日|今度|後で|あとで|前回|先週|翻訳|開かず|やめて|別に)|"
    r"かどうか|してから|と言った|って言った|(?:ない|なくて)ほう|削除して|ネットで|ネット上|サイトの|"
    r"しないで|開かない|を閉じ|を開|後に|と一緒に|とか|または|それから|を起動|と言って|って言って|翻訳して|"
    r"(?<=[A-Za-z0-9ァ-ヺー一-鿿])と(?=[A-Za-z0-9ァ-ヺー一-鿿])"
)
# An ASR turn may include a repeated verb and "can you now?". Only
# consume whole, target-free follow-ups, never a second action or a refusal.
_JA_REPEAT = re.compile(
    rf"(?:[?。!]+(?:(?:今(?:は|すぐ)?)?(?:(?:{_JA_DIRECT}){_JA_END}|開け(?:ますか|ませんか)|できますか))){{1,3}}$"
)
_JA_NOISE = re.compile(
    r"^(?:(?:なぜ|なんで|どうして)(?:開けて|あげて)くれないの[?。]+)?"
    r"(?:(?:私|僕|俺)は)?(?:もう|いやいや|ああ|えーと|あの|えっと|する){1,8}[?。]+"
)
_FOLDER_KIND = {"フォルダ", "フォルダー", "ディレクトリ", "ディレクトリー"}


def _ja_request(clean, *, spoken=False):
    line = re.sub(r"开(?=け|いて)", "開", clean)
    line = re.sub(r"^(?:違います|ちがいます|違うよ|違う|ちがう|いや)[。、,]?", "", line)
    line = re.sub(r"[、,](?:お前|お願い|頼むよ|頼む|ね)$", "", line)
    if spoken:
        # Ignore isolated fillers only. Never split arbitrary sentences and
        # act on the last one, e.g. quoted instructions or a negated request.
        line = _JA_NOISE.sub("", line)
        # Only remove a standalone retry preamble before a named drive.
        # A transcript may join it to the request and voice て as で.
        line = re.sub(
            rf"^(?:ねえ?|ねね|えっと|あの)?[、,。]?(?:じゃあ|では)?[、,。]?"
            rf"(?:もう一度|もう一回|今から|ちょっと)?(?:試してみます|試してみよう|やってみます|テストします)?"
            rf"[、,。]?(?=(?:{_JA_DRIVE}))", "", line, flags=re.I)
        if re.match(rf"^{_JA_DRIVE}の", line, re.I):
            line = re.sub(r"を(?:大|お)?(?:開けで|开けで|あけで|開けて|开けて|あけて)"
                          r"(?=(?:くれ(?:ますか|る)?|ください|ね|よ)?$)", "を開けて", line)
    line = _JA_REPEAT.sub("", line)
    if inverse := _JA_INVERTED.fullmatch(line):
        line = inverse["target"] + "を" + inverse["open"]
    return _JA_CAN_OPEN.sub("開けて", line)


def _drive_letter(word):
    token = (word or "").removesuffix("ドライブ").upper()
    return _JA_DRIVES.get(token, token)


def _spoken_app(label, verb, request):
    # Raising the volume, an ambulance or a first-aid box are not software
    # requests. Correct this ASR confusion only for an entire known app name.
    if ("を" + verb) not in request or not _TITLE.fullmatch(label):
        return None
    from ..app_catalog import canonical_name, known_name
    if not known_name(label):
        return None
    return Target(canonical_name(label))


@dataclass(frozen=True)
class Target:
    name: str
    folder: bool = False
    drive: str = ""
    file_only: bool = False


def _label(text):
    text = text.strip()
    if len(text) > 1 and _QUOTES.get(text[0]) == text[-1]:
        text = text[1:-1].strip()
    return text


def _alias(section, key):
    """Only a complete name from the local file. No regex, paths or arguments."""
    try:
        value = json.loads(_VOICE_FILE.read_text("utf-8-sig"))[section][key]
        if isinstance(value, str) and re.fullmatch(r"[\w-]{2,64}", value):
            return value
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return ""


def drive_vocabulary(drive, folders):
    """Return only voice aliases enrolled for this drive and a known folder."""
    try:
        saved = json.loads(_VOICE_FILE.read_text("utf-8-sig"))
    except (OSError, ValueError):
        return {}
    result = {}
    for section in ("drive_folders", "drive_" + drive):
        group = saved.get(section) if isinstance(saved, dict) else None
        if isinstance(group, dict) and len(group) <= 128:
            for key, value in group.items():
                if isinstance(value, str) and value in folders.values() and re.fullmatch(r"[\w-]{2,64}", key):
                    result[key.casefold()] = value
    return result


def japanese_target(line, folders, *, spoken=False):
    """Only PC/drive-qualified speech can repair a misheard private folder label."""
    if not line or len(line) > 200:
        return None
    clean = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line)).strip("。、!?,")
    bare = _ja_request(clean, spoken=spoken)
    if direct := _JA_ROOT.fullmatch(bare):
        if direct["root"] == "デスクトップ":
            return Target("桌面", True)
        return Target("", True, _drive_letter(direct["root"]))
    # A soft initial consonant can turn ドライブ into トライブ.
    # Repair this only for a locally enrolled folder, never for an
    # arbitrary program or a verb on its own.
    speech_drive = False
    if spoken and re.search(r"(?:いい|いー|イー|[EeＥｅ])(?:トライブ|ドライブ)", bare):
        fixed = re.sub(r"(?:いい|いー|イー|[EeＥｅ])(?:トライブ|ドライブ)", "Eドライブ", bare, count=1)
        speech_drive = fixed != bare and "イードライブ" not in bare
        bare = fixed
    m = _JA_OPEN.fullmatch(bare)
    if not m or m["web"]:
        return None
    label = _label(m["label"])
    kind, drive = m["kind"], _drive_letter(m["drive"])
    desktop = (m["pc"] or "").startswith("デスクトップ")
    if desktop and drive:
        return None
    if desktop and label.startswith("アイコンの"):
        label = label.removeprefix("アイコンの")
    location_kind = kind in _FOLDER_KIND or kind == "ファイル"
    if kind:
        label = _label(re.sub(r"(?:という名前の?|っていう名前の?|という|っていう|って|の)$", "", m["label"]))
    if "ドライブ" in label or "トライブ" in label:
        return None  # Never reinterpret a malformed drive as an application.
    if _JA_DISCUSS.search(label):
        return None
    if spoken and (m["pc"] or drive) and (not kind or kind in _FOLDER_KIND):
        # Private recognition overrides can be scoped to one drive. A
        # different drive, typed input or a trailing qualifier never inherits it.
        corrected = (_alias("drive_" + drive, label) if drive else "") or _alias(
            "drive_folders" if drive else "computer_folders", label)
        if m["verb"] in ("開けて", "開いて", "ひらいて", "あけて") and label.casefold() in folders:
            corrected = folders[label.casefold()]
        if drive and not corrected and re.fullmatch(_JA_DIRECT, m["verb"]):
            from .name_match import spoken_drive_folder
            corrected = spoken_drive_folder(label, folders)
        if corrected and corrected.casefold() in folders and (
            m["verb"] in ("開けて", "開いて", "ひらいて", "あけて")
            # Confusing "open" with "raise" is common in speech. Only a
            # private whole-label match on an explicit drive can repair it.
            or (drive and m["verb"] in ("上げて", "あげて", "あけで") and "を" + m["verb"] in bare)
            or (drive and bare != clean and m["verb"] == "打つだよ")
        ):
            return Target(folders[corrected.casefold()], True, drive)
    if speech_drive and (not drive or label.casefold() not in folders):
        return None
    if spoken and m["lead"] and m["mine"] and not drive and not kind and m["verb"] in ("あけで", "あけて", "開けて"):
        # Some app names are homophones of ordinary or medical words. Require
        # the privately enrolled complete request, not the individual word.
        # Store only the digest in the opt-in local file, never a transcript.
        if name := _alias("app_request_sha256", sha256(clean.encode("utf-8")).hexdigest()):
            return Target(name)
    if spoken and not drive and not location_kind and (
        m["verb"] in ("上げて", "あげて")
        or label == "救急" and m["verb"] in ("開けて", "開いて", "ひらいて", "あけて")
    ):
        return _spoken_app(label, m["verb"], bare)
    if m["verb"] in ("打つだよ", "あけで", "上げて", "あげて"):
        return None
    if label in {"を", "の", "は", "フォルダ", "フォルダー", "ディレクトリ", "ファイル", "アプリ", "ソフト"}:
        return None
    if not (drive or location_kind or label.casefold() in folders):
        label = app_label(label, client=bool(kind))
    if not _TITLE.fullmatch(label) or _NOT_APP.search(label):
        return None
    if not (kind or drive or desktop) and re.fullmatch(_JA_DIRECT, m["verb"]) and folder_key(label):
        return Target(label, True)
    suffix = Path(label).suffix.casefold()
    if drive or location_kind or (not kind and (label.casefold() in folders or suffix in _FILES)):
        if kind and not location_kind:
            return None
        # Keep Japanese particles inside names. Split only explicit parent
        # clauses and pass the individual components to the local resolver.
        parts = re.split(r"(?:フォルダー?)?(?:の中の|の下の|にある|内の)", label)
        if any(not _TITLE.fullmatch(part) for part in parts):
            return None
        registered = label.casefold() in folders
        folder = kind in _FOLDER_KIND or (not kind and registered)
        file_only = kind == "ファイル" or (not folder and suffix in _FILES)
        name = folders[label.casefold()] if registered and folder else "\\".join(parts)
        return Target(("桌面\\" if desktop else "") + name, folder, drive, file_only)
    if _PRONOUN.fullmatch(label) or re.search(_WEB, label, re.I) or (_SITE.fullmatch(label) and not (kind or m["pc"])):
        return None
    return Target(label)


_ZH_VERB = r"(?:打开|启动|开启|运行|调出|开起来|开一下|开下|开一个|开个|开(?=[A-Za-z]|微信|计算器|记事本|网易云|剪映|飞书|谷歌浏览器|火狐|浏览器|画图|钉钉))(?:一下子?|下(?!载)|一个|个)?"
_ZH_LEAD = re.compile(
    r"^(?:(?:早上好|上午好|下午好|晚上好|你好|嗨|诶|哎|那|能不能|能|可以|你|帮我|请你?|帮忙|麻烦你?|拜托你?|给我|"
    r"替我|再|先|现在|可不可以|我想让你|能否|直接|试着|试试|我想要?|我要|麻烦|"
    r"(?:在|从)(?:我(?:的)?)?(?:这台|这部)?(?:电脑|桌面|本机)(?:上面?|里)?)[\s,，。]*){0,8}"
)
_ZH_SUBJECT = re.compile(
    r"^(?:我的?|这台|这个|那个|本机|电脑(?:(?:上面?|里面?)(?:安装)?的?|的|(?=桌面))|桌面(?:上面?|里(?:面)?)?(?:的)?|"
    r"Windows(?:上|里的?)的?|已安装的|本地的|名叫|叫做|叫){0,5}\s*", re.I,
)
_ZH_SUFFIX = re.compile(r"(?:吧|好吗|好嘛|呗|可以吗|行吗|好不好|一下|呀|啦|啊|(?<!喵)喵(?!喵)|嘛|能吗|吗){1,3}$")
# Check reports before removing particles such as 吗. A fuzzy search for
# "name了" could otherwise execute the very action the user is asking about.
OPEN_REPORT = re.compile(
    r"(?:没(?:有|能)?|(?:仍然|还是|一直)没)(?:打开|启动|开启)|"
    r"(?:打开|启动|开启|运行)(?:了(?!解)|过(?!年)|的是)|"
    r"(?:了(?:吗|嘛|没(?:有)?|么|吧|呢|啊)?|有没有|过(?:吗|没(?:有)?|么)|了没有)$"
)
_ZH_KIND = re.compile(r"(?:的)?(?:这个|那个|这款|这一个|这)?(?:电脑版|桌面版|桌面程序|应用程序|客户端|快捷方式|软件|应用|程序|(?<![A-Za-z])APP)$", re.I)
_ZH_PAUSE = re.compile(
    r"^((?:打开|开启|启动|运行|开一下|访问|进入|调出)(?:一下)?)\s*[,、]?\s*"
    r"(?:(?:呃|嗯|哦|那个|这个|就是)\s*[,、]\s*){0,2}"
)
_ZH_IN_BROWSER = re.compile(r"^(?:用|通过|在)?(?:默认)?(?:浏览器|瀏覽器)(?:里面?|中)?\s*[,、]?\s*(?=打开|访问|进入)")


def _zh_request(line, *, website=False):
    # Only remove pauses bordering the verb and polite ending. Keep breaks
    # between objects and all other clauses, including cancellation.
    base = _ZH_LEAD.sub("", line)
    if OPEN_REPORT.search(base):
        return ""
    if website:
        base = _ZH_IN_BROWSER.sub("", base)
    base = re.sub(r"[,、]\s*(?:谢谢(?:你)?|拜托了)$", "", base)
    return _ZH_PAUSE.sub(r"\1", _ZH_SUFFIX.sub("", base).strip())


_EN_OPEN = re.compile(
    r"(?:(?:would|can|could|will) you (?:please )?|please |hey[, ]+){0,3}"
    r"(?P<verb>open|launch|start|run|bring up|fire up)\s+(?:(?:the|my)\s+)?"
    r"(?P<shortcut>(?:desktop )?shortcut (?:(?:for|to|named|called) )?)?(?P<app>.+?)(?P<kind>\s+(?:app|application|client|program|desktop app|(?:desktop )?shortcut))?"
    r"(?P<local>\s+(?:on|from)\s+(?:my |the )?(?:PC|desktop|computer))?"
    r"(?:\s+for me)?(?:,?\s+please)?[.]?", re.I,
)


def app_label(name, *, client=False):
    """Fold only complete product names. Preserve other labels, versions and qualifiers."""
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", name))
    if client:
        key = re.sub(r"(?:的|の)?(?:客户端|客戶端|桌面版|电脑版|アプリ|クライアント|(?:desktop)?app|client)$",
                     "", key, flags=re.I)
    if re.fullmatch(r"(?:ウェブ|ウエブ|web)?ブラウザー?", key, re.I):
        return "ブラウザ"
    if key in {"浏览器", "瀏覽器", "默认浏览器"}:
        return "浏览器"
    browser = re.sub(r"(?:の|的)?(?:浏览器|瀏覽器|ブラウザー?|browser)$", "", key, flags=re.I)
    if re.fullmatch(r"(?:(?:google|谷歌)?chrome|(?:グーグル)?クロー?ム)", browser, re.I):
        return "Chrome"
    if re.fullmatch(r"(?:(?:microsoft|ms|微软|微軟)?edge|(?:マイクロソフト)?エッジ)", browser, re.I):
        return "Edge"
    if re.fullmatch(r"(?:mozilla)?firefox|ファイアフォックス", browser, re.I):
        return "Firefox"
    if client and _is_chatgpt(key) and key.casefold() != "gpt":
        return "ChatGPT"
    return name


def application_name(line):
    """Parse a complete Chinese/English launcher request. Leave sites and files to their own routes."""
    if not line or len(line) > 200:
        return ""
    line = unicodedata.normalize("NFKC", line).strip()
    if en := _EN_OPEN.fullmatch(line):
        name = en["app"].strip()
        explicit = en["kind"] or en["shortcut"] or en["local"] or en["verb"].lower() != "open"
    else:
        from .feedback import _CAPABILITY
        if _CAPABILITY.fullmatch(re.sub(r"\s+", "", line)):
            return ""
        base = _zh_request(line)
        match = re.fullmatch(
            rf"(?:(?P<verb>{_ZH_VERB})\s*(?P<obj>.+?)|(?:把|将)?\s*(?P<subject>.+?)\s*"
            rf"(?:给我|给|帮我|替我|先)?(?:打开|启动|开启|运行|调出来?|开起来|开一下|开下))", base)
        if not match:
            return ""
        raw = (match["obj"] or match["subject"]).strip()
        if re.search(r"^(?:请勿|不|别|禁止|怎么|如何|假如|如果|之前|给我说|下次|明天|你说|她说|我说)", raw):
            return ""
        if "桌面共享" in raw:
            return ""
        name = _ZH_SUBJECT.sub("", raw)
        if "桌面" in raw:
            name = re.sub(r"^(?:应用程序|应用|程序|软件|快捷方式)(?=\s|[A-Za-z「『“])\s*", "", name)
        explicit = bool(_ZH_KIND.search(name) or re.search(r"本机|电脑|桌面|本地|启动|运行", line))
        name = _ZH_KIND.sub("", name).strip()
    name = app_label(_label(name), client=bool(explicit))
    if not _TITLE.fullmatch(name) or _PRONOUN.fullmatch(name) or _NOT_APP.search(name):
        return ""
    if re.search(r"(?<=.)和(?=.)|[.](?!exe$)|(?:^|\s)-|--|\.exe\s|\b(?:for|on|from|using|at)\b", name, re.I):
        return ""
    if re.search(_WEB, name, re.I) or (_SITE.fullmatch(name) and not explicit):
        return ""
    return name


def close_name(line):
    """A named ordinary foreground window only. No force, inferred pronoun or multi-action text."""
    if not line or len(line) > 180:
        return ""
    base = unicodedata.normalize("NFKC", line).strip()
    base = _ZH_SUFFIX.sub("", _ZH_LEAD.sub("", base)).strip()
    match = re.fullmatch(
        r"(?:(?:关闭|关掉|关一下|退出)(?:一下)?\s*(.+?)|"
        r"(?:把|将)?\s*(.+?)\s*(?:给我|帮我)?(?:关掉|关闭|退出|关了|关一下)|"
        r"(?:close|quit|exit)\s+(?:the\s+)?(.+?)(?:\s+please)?[.]?|"
        r"(?:ちょっと|もう|じゃあ)?\s*(.+?)\s*(?:を)?(?:閉じて|閉めて|終了して)(?:ください|くれ|ね|よ)?)",
        base, re.I,
    )
    if not match:
        return ""
    name = _label(next(part for part in match.groups() if part))
    name = _ZH_KIND.sub("", _ZH_SUBJECT.sub("", name)).strip()
    if not _TITLE.fullmatch(name) or _NOT_APP.search(name) or _PRONOUN.fullmatch(name) or _SITE.search(name):
        return ""
    if re.search(r"全[部关]|所有|进程|后台|别的|当前|这个|那个|看屏|共享|一起看|镜头|窗口|"
                 r"切换|开关|面板|(?:^|\s)-|--|(?<=.)和(?=.)|[.](?!exe$)|\b(?:force|kill|all|window)\b",
                 name, re.I):
        return ""
    return name


# Direct home pages never accept arbitrary links, parameters or search terms.
# The ordinary trusted-domain and first-visit checks still run in open_url.
_HOMES = {
    "chatgpt": "chatgpt.com",
    "b站": "www.bilibili.com", "哔哩哔哩": "www.bilibili.com", "bilibili": "www.bilibili.com",
    "ビリビリ": "www.bilibili.com", "びりびり": "www.bilibili.com", "bilibili動画": "www.bilibili.com",
    "youtube": "www.youtube.com", "油管": "www.youtube.com", "ユーチューブ": "www.youtube.com",
    "google": "www.google.com", "谷歌": "www.google.com", "グーグル": "www.google.com",
    "github": "github.com", "百度": "www.baidu.com", "知乎": "www.zhihu.com",
    "claude": "claude.ai", "bing": "www.bing.com", "netflix": "www.netflix.com",
}
_ZH_SITE = r"(?:官方网站|官方主页|官方网页|官网|网站|网页|主页|首页)"
_EN_SITE = r"(?:(?:official\s+)?(?:web\s*site|site|home\s*page|web\s*page))"
_JA_SITE = re.compile(r"(?:の)?(?:公式(?:の)?)?(?:(?:ウェブ|ウエブ|web)?サイト|ホームページ|ページ)$", re.I)
_SITE_EN = re.compile(
    r"(?:(?:would|could|can|will) you (?:please )?|please |hey[, ]+){0,3}"
    r"(?:open|visit|go to|take me to|browse to|launch|start)\s+(?:the\s+)?"
    rf"(?:{_EN_SITE}\s+(?:(?:for|of)\s+)?(?P<prefix>.+?)"
    rf"|(?P<name>.+?)(?P<suffix>(?:['’]s)?\s+{_EN_SITE})?)"
    r"(?:\s+for me)?(?:,?\s+please)?[.]?", re.I,
)
_SITE_ZH = re.compile(
    r"(?:(?:打开(?:一下|下)?|访问|进入|开一下|开下|开启|启动|开个|开|上)\s*(?P<after>.+?)"
    r"|(?:把|将)?\s*(?P<before>.+?)\s*(?:给我|帮我)?(?:打开|开启|开一下))", re.I,
)
_SITE_ZH_SUFFIX = re.compile(rf"\s*(?:的)?\s*{_ZH_SITE}$")
_SITE_ZH_PREFIX = re.compile(rf"^{_ZH_SITE}[:：]?\s*")
_SITE_INVALID = re.compile(
    r"这(?:个|家)|那个|某个|一个|随便|什么|哪个|官方|所有|刚刚|上一个|不许|先别|不要|用户|桌面|文件|盘符|[a-z]\s*盘|"
    r"\b(?:drive|folder|directory|file|local|desktop|documents|downloads)\b|"
    r"搜索|搜一下|打开|帮我|可以|名字|然后|看看|请把|把这个|帮忙|和|密码|账号|账户|登录|"
    r"どの|どれ|この|その|あの|私の|フォルダー?|ファイル|ドライブ|開か|開け|開いて|するな|"
    r"\b(?:this|that|it|my|any|some|our|your|his|her|all|another|first|previous|last|their|a|an|the|"
    r"to|for|of|open|include|and|or|then|on|please|help|can|login|account|official|website|url|password)\b", re.I,
)


def _is_chatgpt(name):
    return re.fullmatch(_CHAT_GPT, name, re.I) is not None


def _home_key(name):
    key = re.sub(r"[\s・]+", "", unicodedata.normalize("NFKC", name)).casefold()
    return "chatgpt" if _is_chatgpt(key) else key


def _site_request(line):
    """Return a known home or one explicitly named website. Never infer a URL from arbitrary text."""
    if not line or len(line) > 200:
        return ""
    line = unicodedata.normalize("NFKC", line).strip()
    if en := _SITE_EN.fullmatch(line):
        name = en["prefix"] or en["name"]
        explicit = en["prefix"] or en["suffix"]
    elif JA_VERBS.search(line):
        clean = re.sub(r"\s+", "", line).strip("。、!?,")
        ja = _JA_OPEN.fullmatch(_ja_request(clean))
        if (not ja or ja["pc"] or ja["mine"] or ja["drive"] or ja["kind"]
                or not re.fullmatch(_JA_DIRECT, ja["verb"]) or _JA_DISCUSS.search(ja["label"])):
            return ""
        name, explicit = _JA_SITE.subn("", ja["label"])
    else:
        base = _zh_request(line, website=True)
        if not (zh := _SITE_ZH.fullmatch(base)):
            return ""
        name = (zh["after"] or zh["before"]).strip()
        name = re.sub(r"^(?:我的|那个)|(?:看看|看一下)$", "", name).strip()
        name, explicit = _SITE_ZH_SUFFIX.subn("", name)
        if not explicit:
            name, explicit = _SITE_ZH_PREFIX.subn("", name)
    name = _label(name)
    key = _home_key(name)
    if key in _HOMES:
        return key
    if (not explicit or not re.fullmatch(r"[\w][\w +·・-]{0,53}", name)
            or _SITE_INVALID.search(name) or _NOT_APP.search(name) or _PRONOUN.fullmatch(name)
            or re.search(_WEB, name, re.I) or re.fullmatch(_ZH_SITE, name)):
        return ""
    return name


def home_url(line):
    name = _site_request(line)
    return "https://" + _HOMES[name] + "/" if name in _HOMES else ""


def homepage_for_name(name):
    # Models may include a spoken site marker in the label. Only a known
    # homepage can lose that marker, never build a URL from arbitrary words.
    key = _home_key(name)
    if key not in _HOMES:
        key = _home_key(_JA_SITE.sub("", _SITE_ZH_SUFFIX.sub("", key)))
    host = _HOMES.get(key)
    return "https://" + host + "/" if host else ""


def requested_site(text):
    """Only an explicit website launch with no built-in home may use official-site lookup."""
    # Share the command length, control-character and invocation-prefix rules.
    from .commands import _open_line
    name = _site_request(_open_line(text))
    return name if name and name not in _HOMES else None
