"""Whole-utterance browser controls. Never infer a browser from a foreground window."""
import re
import unicodedata

from .commands import LocalCommand, _line, _number, _unquote


_BROWSERS = {
    "chrome": r"(?:google|谷歌)?chrome|谷歌(?=浏览器)|(?:グーグル)?クロー?ム|크롬",
    "edge": r"(?:microsoft|ms|微软)?edge|微软(?=浏览器)|(?:マイクロソフト)?エッジ|엣지",
    "firefox": r"(?:mozilla)?firefox|火狐|ファイアフォックス|파이어폭스",
    "brave": r"brave", "vivaldi": r"vivaldi", "opera": r"opera",
}
_GENERIC = r"浏览器|browser|ブラウザー?|브라우저"
# Do not interpret a browser brand inside another application's name.
_APP = ("(?:(?:" + "|".join(_BROWSERS.values()) + rf")(?:{_GENERIC})?|{_GENERIC})"
        r"(?=$|[^a-z0-9]|window|tab|video|s$)")
_SITES = {
    "bilibili": r"b站|bilibili|哔哩哔哩|哔站|ビリビリ|빌리빌리",
    "youtube": r"youtube|油管|ユーチューブ|유튜브",
    "niconico": r"niconico|ニコニコ(?:動画)?|니코니코",
}
_TAB = r"标签页|标签|选项卡|页签|网页|页面|tab|タブ|탭"
_WINDOW = r"窗口|视窗|window|ウ[ィイ]ンド[ウー]|창"
_VIDEO = r"视频|影片|video|動画|동영상|영상"
_NUM = r"(?:[0-9]{1,4}|[零一二两三四五六七八九十百]{1,5})"
_ORDINAL = rf"(?:第{_NUM}(?:个|张|条|号)?|{_NUM}号)"
_EN_ORDINALS = "first second third fourth fifth sixth seventh eighth ninth tenth".split()
_KO_ORDINALS = "첫 두 세 네 다섯 여섯 일곱 여덟 아홉 열".split()
_CLOSE = r"关闭|关掉|关上(?!次)|关了|退出|(?<!相)关(?![系于联注键])"
_SWITCH = r"切换到|切换至|切到|切回到?|切换|转到|跳到"
_OPEN = r"打开|点开|点击|播放|开一下|点一下"
_RECENT = r"(?:我)?(?:刚才|刚刚|最近|上次|刚)我?(?:打开|开启|使用|用过|切到|访问)?了?的?(?:那个|这个)?"
_CURRENT = (r"(?:当前|现在|目前|前台|最前面|正在|这个|这一个|那个|已经?|現在|今|현재)"
            r"(?:已经?)?(?:打开|显示|使用)?的?")
_SCOPE = r"(?:里(?:面)?|上(?:面)?|中|内)?的?"
_TITLE = r"(?:标题(?:为|是|包含|含有|带有|叫|[里中]有)|名字(?:为|是|叫|[里中]有)|叫做?|名为|带有|包含)"
_SITE_TITLE = r"b站|哔哩哔哩|哔站|油管|百度|淘宝|京东|知乎|微博|抖音|小红书|谷歌|必应"
_JA_LEAD = r"(?:それ)?じゃ[あー]?|では|そしたら|ねえ"
_JA_IMPERATIVE = r"(?:閉じて|閉めて|とじて|しめて|終了して)(?:くれる|くれ|ください|下さい|ほしい|ね|よ)?"
_JA_CLOSE = rf"(?:{_JA_IMPERATIVE}|閉じる|閉める|とじる|しめる)"
_KO_CLOSE = r"(?:닫아|종료해)(?:줘|주세요)?"
_ZH_CLOSE = r"(?:关掉|关闭|关了|关上|关一下|关|退出)"
_JA_REF = r"(?:それ|あれ|(?:さっき|先ほど)(?:の|開いたの?)(?:やつ|もの|タブ|ページ)?)(?:だけ)?"
_ZH_REF = r"(?:它|那个|(?:刚才|刚刚)(?:打开)?的?(?:那个|那一页)?)"
# These short follow-ups may only use an already bound tab. A browser name,
# site, window or plural instruction must never be consumed as a pronoun.
_FOLLOW_UP = re.compile(
    r"(?:閉じて|閉めて|とじて|しめて)(?:くれ|ください|下さい|ね|よ)?|关掉|关一下|"
    rf"(?:(?:{_JA_LEAD})[、,]?(?:{_JA_REF})?|{_JA_REF})[をは]?{_JA_CLOSE}|"
    rf"(?:那(?:就)?,?(?:帮我|给我)?(?:把?{_ZH_REF})?|把?{_ZH_REF})(?:帮我|给我)?{_ZH_CLOSE}(?:吧|呗|一下)?|"
    rf"(?:那(?:就)?[,]?)?{_ZH_CLOSE}{_ZH_REF}(?:吧|呗)?|(?:关掉|关了)吧|"
    r"(?:then)?close(?:it|thatone|that(?:tab|page)?|thetab(?:you|I)justopened)(?:please)?|"
    rf"(?:(?:그럼|그러면)(?:그거|아까그거)?|그거|아까그거)[을를]?{_KO_CLOSE}", re.I,
)
# A bulk close is a separate, closed grammar. Never remove words such as
# "all" from the ordinary parser: "all tabs" is not "all browser windows".
_CLOSE_OBJECT = re.compile(
    rf"{_ZH_CLOSE}(?:一下)?(.+?)(?:吧|呗)?|"
    rf"(?:把|将)?(.+?)(?:帮我|给我)?{_ZH_CLOSE}(?:吧|呗)?|"
    r"(?:close|quit|exit)(.+?)(?:please)?|"
    rf"(?:(?:{_JA_LEAD})[、,]?)?(.+?)を?{_JA_CLOSE}|"
    rf"(.+?)[을를]?{_KO_CLOSE}", re.I,
)
_ALL_JA = r"(?:全部|全て|すべて|ぜんぶ|全)"
_ALL_ZH = r"(?:所有|全部|全都|统统|全)"
_APP_WINDOWS = rf"({_APP})(?:(?:的|の|의)?(?:窗口|视窗|ウ[ィイ]ンド[ウー]|창))?"
_BULK_TARGETS = tuple(re.compile(pattern, re.I) for pattern in (
    rf"{_ALL_ZH}的?(?:已?打开的)?{_APP_WINDOWS}(?:全部|都)?",
    rf"(?:已?打开的)?{_APP_WINDOWS}{_ALL_ZH}都?",
    rf"({_APP})的?{_ALL_ZH}的?(?:窗口|视窗)都?",
    rf"{_ALL_JA}の?{_APP_WINDOWS}",
    rf"(?:開いている)?{_APP_WINDOWS}を?{_ALL_JA}",
    rf"({_APP})の?{_ALL_JA}の?ウ[ィイ]ンド[ウー]",
    rf"(?:all(?:of)?(?:the|my)?|every)(?:open)?({_APP})(?:windows?|(?<=browser)s)?",
    rf"all(?:the)?windows(?:in|of)({_APP})",
    rf"모든{_APP_WINDOWS}",
    rf"{_APP_WINDOWS}[을를]?(?:모두|전부|다)",
    rf"({_APP})의?모든창",
))
_UNNAMED_ALL = re.compile(
    rf"{_ALL_ZH}(?:的?窗口)?|{_ALL_JA}(?:の?ウ[ィイ]ンド[ウー])?|"
    r"all(?:of)?(?:them|windows)?|everything|모든창|모두|전부|다", re.I,
)
# Unsupported requests for a collection of tabs can be clarified locally.
# Match only a complete object. Mentioning those words in a story isn't enough.
_CHAT_GPT = r"(?:(?:chat|チャット)?(?:g[pb]t|ジー?[ピビ]ー?ティー?))"
_SITE_NAME = "(?:" + "|".join(_SITES.values()) + rf"|{_SITE_TITLE}|{_CHAT_GPT}|github|google|bing|netflix)"
_TAB_SCOPE = rf"(?:(?:{_APP}|{_SITE_NAME})(?:里的?|中的?|上的?|的|の|의)?)?"
_PLURAL = rf"(?:{_ALL_ZH}的?|{_ALL_JA}の?|(?:all|every)(?:the|my)?|모든|모두|전부|다)"
_TAB_NOUN = rf"(?:{_TAB}|tabs|pages?)"
_ALL_TABS = re.compile(
    rf"(?:{_PLURAL}{_TAB_SCOPE}{_TAB_NOUN}|{_TAB_SCOPE}{_PLURAL}{_TAB_NOUN}|"
    rf"{_TAB_SCOPE}{_TAB_NOUN}[を을를]?{_PLURAL})(?:都|in(?:{_APP}))?", re.I,
)
# In speech, a site name can come after the imperative and a short pause.
# A named site in a browser denotes a tab, never the entire browser process.
_PAGE_REF = r"(?:(?:この|その|あの|さっきの|さっき開いた|この前開いた|那个|这个|刚才打开的)[、,]?)?"
_PAGE_PARENT = rf"(?:(?P<parent>{_APP})(?:里的?|上的?|中的?|的|の|上の|で開いた)[、,]?)?"
_PAGE_NOUN = rf"(?:{_TAB}|{_GENERIC}|网站|(?:ウェブ|ウエブ|web)?(?:ページ|サイト))"
_PAGE_LINK = r"(?:[、,]?(?:[の的]|所在的)[、,]?|[、,])?"
_NAMED_PAGE = re.compile(
    rf"{_PAGE_REF}{_PAGE_PARENT}{_PAGE_REF}(?P<site>{_SITE_NAME})"
    rf"(?P<link>{_PAGE_LINK})(?P<noun>{_PAGE_NOUN})", re.I,
)
_UNCLEAR_PAGE = re.compile(
    rf"{_PAGE_REF}{_PAGE_PARENT}{_PAGE_REF}(?:"
    rf"(?:{_SITE_NAME}){_PAGE_LINK}(?:{_WINDOW}|{_APP}|アプリ|ソフト|程序|应用|软件|やつ|"
    rf"(?:{_PAGE_NOUN})(?:を?{_PLURAL})|(?:{_PLURAL}){_PAGE_NOUN})|"
    rf"{_CHAT_GPT}(?:{_PAGE_LINK}(?:{_APP})(?:{_WINDOW}))?|"
    r"(?:この|その|あの)ブラウザー?|(?:ウェブ|ウエブ|web)?サイト|网站)", re.I,
)
_UNRECOGNISED_PAGE = re.compile(
    rf"{_PAGE_REF}{_PAGE_PARENT}{_PAGE_REF}(?P<label>[a-z0-9_ァ-ヴー一-龯-]{{1,40}})"
    rf"[、,]?の[、,]?(?:ブラウザー?|(?:ウェブ|ウエブ|web)?(?:サイト|ページ)|タブ)", re.I,
)
_INVERTED_PAGE = re.compile(
    rf"{_PAGE_REF}(?:{_SITE_NAME}|(?:[\wー]{{1,32}}[のを]?)?(?:{_PAGE_NOUN}|{_APP}|{_WINDOW}))", re.I,
)
# Reserve quoted, interrogative and negative references from the generic
# application closer. This pattern cannot authorise an action or a reply.
_REFERENCE_MENTION = re.compile(
    rf"(?:{_JA_LEAD}|{_JA_REF}|{_ALL_JA})[、,]?[をは]?{_JA_CLOSE}"
    r"(?=$|[。!?？！』」”]|って|と言|とは)|"
    rf"(?:那(?:就)?|{_ZH_REF}|全部|全都|不要|别)(?:不[要用]|别)?{_ZH_CLOSE}(?:吧|呗|吗|[?？。!！]|$)|"
    r"(?:^|[「『“])(?:关掉|关了)吧|(?:閉じ|閉め|とじ|しめ)ないで|"
    r"close(?:it|thatone|that|everything|all(?:ofthem)?)(?:please)?(?![a-z])|"
    r"(?:그럼|아까그거|그거|모두|전부)[을를]?닫", re.I,
)
# Only a single request can authorize a direct local action.
_UNSAFE = re.compile(
    r"[?？,，。;；!！\r\n]|不要|别关|别切|不想|不准|怎么|如何|是否|为什么|假如|如果|"
    r"然后|接着|同时|或者|以及|所有|全部|每个|批量|自动|命令|指令|快捷键|设置|设定|"
    r"\b(?:and|or|all|every|then|if|never|not|settings?|how|why|when)\b|全て|すべて|ぜんぶ|모든|전부|모두", re.I,
)


def _browser_name(app):
    return next((name for name, aliases in _BROWSERS.items() if re.match(aliases, app, re.I)), "")


def _bulk_object(compact):
    match = _CLOSE_OBJECT.fullmatch(compact)
    return next(part for part in match.groups() if part) if match else ""


def spoken_initials(value):
    """Join spelled-out initials, retaining spaces in names like Visual Studio Code."""
    return re.sub(r"(?<![a-z0-9])(?:[a-z0-9]\s+){1,15}[a-z0-9](?![a-z0-9])",
                  lambda match: "".join(match[0].split()), value, flags=re.I)


def japanese_close_subject(line):
    """Extract the whole object, retaining qualifiers for the caller to validate."""
    body = re.sub(rf"^(?:{_JA_LEAD}|ちょっと|もう)[、,。]?", "", line, count=1)
    if prefix := re.match(rf"{_JA_IMPERATIVE}[、,。]?", body):
        return body[prefix.end():].removesuffix("を"), True
    if normal := re.fullmatch(rf"(.+?)(?:を|は)?[、,]?{_JA_IMPERATIVE}", body):
        return normal[1], False
    return "", False


def _spoken_window(compact):
    subject, _ = japanese_close_subject(compact)
    if not subject:
        subject = _bulk_object(compact)
    # Consume a pause at the verb/object boundary, never between two names.
    match = re.fullmatch(
        rf"[、,]?(?:(?:その|この|あの|那个|这个|the|my)[、,]?)?"
        rf"(?P<app>{_APP})(?:[の的]?(?:{_WINDOW}))?[、,]?", subject, re.I)
    if not match:
        return None
    args = {"action": "close_window"}
    if browser := _browser_name(match["app"]):
        args["browser"] = browser
    return LocalCommand("browser_control", args)


def _site_close(compact):
    """Return tab arguments, {} for a necessary clarification, or None for other intents."""
    if not re.search(rf"{_PAGE_NOUN}|{_CHAT_GPT}|{_WINDOW}|アプリ|程序|应用|软件", compact, re.I):
        return None
    subject, inverted = japanese_close_subject(compact)
    if not subject:
        subject = _bulk_object(compact)
    if not subject:
        return None
    if match := _NAMED_PAGE.fullmatch(subject):
        title = match["site"]
        if re.fullmatch(_CHAT_GPT, title, re.I):
            title = "ChatGPT"
        elif re.fullmatch(_GENERIC, match["noun"], re.I) and not match["link"]:
            # 谷歌浏览器 is an application name, not a Google search tab.
            return None
        args = {"action": "close_tab", "title": title}
        if match["parent"] and (browser := _browser_name(match["parent"])):
            args["browser"] = browser
        return args
    if _UNCLEAR_PAGE.fullmatch(subject):
        return {}
    # A partial transcription is not enough to infer a specific website.
    # Leave browser names and ordinary positional selectors to the main parser.
    if partial := _UNRECOGNISED_PAGE.fullmatch(subject):
        if not re.fullmatch(rf"{_APP}|{_ALL_JA}|{_CURRENT}|{_NUM}(?:番目|つ目)", partial["label"], re.I):
            return {}
    if (inverted and _INVERTED_PAGE.fullmatch(subject)
            and not re.search(r"ない|いいの|ですか|って|言っ|たら|そして|から|開い|開け|閉じ|閉め|して|次に", subject)):
        return {}
    return None


def _spoken_close(line):
    compact = re.sub(r"\s+", "", line)
    if _FOLLOW_UP.fullmatch(compact):
        return LocalCommand("browser_control", {"action": "close_tab", "recent": True})
    subject = _bulk_object(compact)
    for pattern in _BULK_TARGETS:
        if match := pattern.fullmatch(subject):
            args = {"action": "close_all_windows"}
            if browser := _browser_name(match[1]):
                args["browser"] = browser
            return LocalCommand("browser_control", args)
    return None


def _request_line(text):
    if not isinstance(text, str) or not text or len(text) > 600 or re.search(r"[?？]", text):
        return ""
    line = unicodedata.normalize("NFKC", text)
    # The shared opener strips 那就. Keep the cue for an objectless follow-up.
    line = re.sub(r"^\s*那就(?=\s*(?:关掉|关了|关闭)(?:吧|呗)?[\s。.!]*$)", "那", line)
    return _line(line).removesuffix(".")


def needs_browser_target(text: str) -> bool:
    """An explicit plural close without a named object needs clarification."""
    return bool(_UNNAMED_ALL.fullmatch(_bulk_object(re.sub(r"\s+", "", _request_line(text)))))


def needs_browser_clarification(text: str) -> bool:
    """Clarify incomplete page targets and unsupported plural requests locally."""
    compact = re.sub(r"\s+", "", _request_line(text))
    if _spoken_window(compact):
        return False
    subject = _bulk_object(compact)
    return bool(_UNNAMED_ALL.fullmatch(subject) or _ALL_TABS.fullmatch(subject) or _site_close(compact) == {})


def _imperative(line):
    """Extract the action first. Only the target grammar may consume the rest."""
    line = re.sub(r"(?:吧|呗|啦|呀|啊|喵|一下子?|\s+please)$", "", line, flags=re.I).strip()
    line = re.sub(r"^在(.+?)(?:帮我|给我)?(" + _OPEN + r")(?=第)", r"\2\1", line)
    for op, verbs in (("close", _CLOSE), ("switch", _SWITCH), ("open", _OPEN)):
        if match := re.fullmatch(rf"(?:{verbs})(?:一下子?|下)?\s*(.+)", line):
            return op, match[1]
    if match := re.fullmatch(rf"(?:把|将)?(.+?)(?:帮我|给我)?({_CLOSE}|{_OPEN}|切到前台)", line):
        verb = match[2]
        return ("close" if re.fullmatch(_CLOSE, verb) else "switch" if verb == "切到前台" else "open"), match[1]

    for op, verbs in (("close", "close|quit"), ("switch", "switch to|go to"), ("open", "open|play|click on|click")):
        if match := re.fullmatch(rf"(?:{verbs})\s+(?:(?:the|my)\s+)?(.+)", line, re.I):
            return op, _english_target(match[1])
    # Japanese and Korean put the command after the object.
    target = re.sub(r"\s+", "", line)
    for op, verbs in (("close", rf"を?{_JA_CLOSE}|[을를]?{_KO_CLOSE}"),
                      ("switch", r"に切り替えて|(?:으로|로)전환해"),
                      ("open", r"を?(?:開いて|再生して|クリックして)|[을를]?(?:열어|재생해)")):
        suffix = "" if op == "close" else r"(?:ください|줘|주세요)?"
        if match := re.fullmatch(rf"(.+?)(?:{verbs}){suffix}", target):
            value = match[1]
            if title := re.fullmatch(rf"(?:제목에)?(.+?)(?:と書かれた|[가이]있는)(.*?)({_WINDOW}|{_TAB})", value):
                value = f"{title[2]}标题为{title[1]}的{title[3]}"
            value = re.sub(rf"({_NUM})(?:番目|つ目|번째)の?", r"第\1个", value)
            for n, word in enumerate(_KO_ORDINALS, 1):
                value = value.replace(word + "번째", f"第{n}个")
            return op, value.replace("の", "的").replace("에서", "上").replace("의", "的")
    return None, ""


def _english_target(value):
    # Keep multi-word title text intact while normalising the surrounding syntax.
    suffix = ""
    value = re.sub(rf"^(.+?)\s+in\s+(?:the\s+)?({_APP})$", r"\2 \1", value, flags=re.I)
    if title := re.fullmatch(r"(.+?)\s+(window|tab)\s+(?:titled|named|called)\s+(.+)", value, re.I):
        value, suffix = title[1], f"标题为{title[3]}的{title[2]}"
    elif title := re.fullmatch(r"(window|tab)\s+(?:titled|named|called)\s+(.+)", value, re.I):
        value, suffix = "", f"标题为{title[2]}的{title[1]}"
    value = re.sub(r"^(.*?)\s+(?:in|on|of)\s+(?:the\s+)?(.+)$", r"\2的\1", value, flags=re.I)
    value = re.sub(r"(?:this|current|active)\s+", "当前", value, flags=re.I)
    value = re.sub(r"(?:recently opened|last opened)\s+", "刚才打开的", value, flags=re.I)
    value = re.sub(r"(?:web\s*)?page\b", "页面", value, flags=re.I)
    value = re.sub(r"(tab|video|window)\s+#?([0-9]+)", r"第\2个\1", value, flags=re.I)
    value = re.sub(r"([0-9]+)(?:st|nd|rd|th)\s+", r"第\1个", value, flags=re.I)
    for n, word in enumerate(_EN_ORDINALS, 1):
        value = re.sub(rf"(?<![a-z]){word}\s+", f"第{n}个", value, flags=re.I)
    return value + suffix


def _context(value, args):
    if match := re.match(_RECENT, value):
        args["recent"] = True
        return value[match.end():]
    return re.sub(rf"^(?:{_CURRENT})", "", value, count=1)


def _selector(value):
    """An invalid or ambiguous selector must never degrade to the current target."""
    if not value:
        return {}
    if re.fullmatch(_ORDINAL, value):
        number = _number(re.search(_NUM, value)[0])
        return {"index": number} if 1 <= number <= 100 else None
    value = re.sub(r"的(?:那个|这个)?$", "", value)
    marker = re.match(_TITLE, value)
    raw = value[marker.end():] if marker else value
    title = _unquote(raw).strip()
    if not marker and title == raw and not re.fullmatch(rf"[a-z][a-z0-9_.+-]*|{_SITE_TITLE}", title, re.I):
        return None
    if not re.fullmatch(r"[\w .+()·#-]{1,120}", title) or re.search(
            rf"(?:{_CLOSE}|{_SWITCH}|{_OPEN}|{_ORDINAL}|标签页|窗口)|"
            r"\b(?:close|open|switch|other|next|last|any|another|a|an|one|tab|window)\b",
            title, re.I):
        return None
    return {"title": title}


def _video(target, args):
    end = re.fullmatch(rf"(.*?)({_ORDINAL})(?:{_VIDEO})", target, re.I)
    if not end or not 1 <= (number := _number(re.search(_NUM, end[2])[0])) <= 50:
        return None
    scope = _context(end[1], args)
    for site, names in _SITES.items():
        if match := re.match(names, scope, re.I):
            args["site"] = site
            scope = scope[match.end():].removeprefix("的")
            break
    if not re.fullmatch(rf"(?:网页|页面|网站|首页|主页|搜索结果页?|标签页)?{_SCOPE}", scope):
        return None
    return LocalCommand("browser_control", dict(args, action="open_video", number=number))


def _target(op, value):
    # Spaces between words in a title matter. Remove only structural spaces.
    if not re.search(rf"{_TITLE}|[「『“\"']", value):
        value = spoken_initials(value)
    value = re.sub(r"(?<![a-z0-9]) +| +(?![a-z0-9])", "", value, flags=re.I)
    value = re.sub(r"^(google|microsoft|mozilla) +", r"\1", value, flags=re.I)
    value = re.sub(rf" +(?={_GENERIC}|{_WINDOW}|{_TAB}|{_VIDEO})", "", value, flags=re.I)
    value = re.sub(r"^(?:在|把|将)?(?:我的)?", "", value)
    args = {}
    if op == "close" and (match := re.match(
            r"^(?:在)?(后台|最小化|background|minimized)(?:运行|打开|挂着)?的?\s*", value, re.I)):
        args["scope"] = "minimized" if match[1].casefold() in {"最小化", "minimized"} else "background"
        value = value[match.end():]
    value = _context(value, args)
    # A spoken title can precede the application, as in “标题里有 GitHub 的 Chrome 窗口”.
    if named := re.fullmatch(rf"({_TITLE}.+?)的(?:那个)?({_APP})({_WINDOW})?", value, re.I):
        value = named[2] + named[1] + "的窗口"
    # “第二个 Chrome 窗口” and “Chrome 的第二个窗口” identify the same window.
    app = re.match(rf"({_ORDINAL})?({_APP})", value, re.I)
    if not app and re.match(rf"[\w-]+(?:{_GENERIC})", value, re.I):
        return None
    if app:
        if browser := _browser_name(app[2]):
            args["browser"] = browser
        rest = value[app.end():]
        child = _context(re.sub(rf"^{_SCOPE}", "", rest), args)
        if app[1] and re.match(rf"{_SCOPE}{_ORDINAL}(?:{_TAB}|{_VIDEO})$", rest, re.I):
            child = "窗口的" + child  # “第二个浏览器的第三个标签页”
        value = (app[1] or "") + child
    if op == "open" or re.search(rf"(?:{_TAB})$", value, re.I):
        if parent := re.fullmatch(rf"(.*?)(?:{_WINDOW}){_SCOPE}(.+)", value, re.I):
            selection = _selector(parent[1])
            if selection is None:
                return None
            args.update({"window_" + key: val for key, val in selection.items()})
            value = _context(parent[2], args)
        if op == "open":
            return _video(value, args)
        noun = re.search(rf"(?:{_TAB})$", value, re.I)
        kind = "tab"
    else:
        if not app:
            return None  # “关闭窗口” is not explicit permission to close a browser.
        noun = re.search(rf"(?:{_WINDOW})$", value, re.I)
        if not noun and rest:
            return None
        kind = "window"
    selection = _selector(value[:noun.start()] if noun else value)
    if selection is None:
        return None
    if kind == "tab" and re.fullmatch(_CHAT_GPT, selection.get("title", ""), re.I):
        selection["title"] = "ChatGPT"
    return LocalCommand("browser_control", dict(args, action=f"{op}_{kind}", **selection))


def browser_command(text: str) -> LocalCommand | None:
    if not (line := _request_line(text)):
        return None
    compact = re.sub(r"\s+", "", line)
    if window := _spoken_window(compact):
        return window
    site = _site_close(compact)
    if site is not None:
        return LocalCommand("browser_control", site) if site else None
    if command := _spoken_close(line):
        return command
    line = re.sub(rf"^(?:{_JA_LEAD})[、,]?\s*", "", line, count=1)
    if not line or _UNSAFE.search(line):
        return None
    op, value = _imperative(line)
    return _target(op, value) if op else None


def browser_intent(text: str) -> bool:
    """Also reserve malformed controls so a generic app close cannot replace them."""
    if not isinstance(text, str) or not text:
        return False
    if browser_command(text) or needs_browser_clarification(text):
        return True
    raw = unicodedata.normalize("NFKC", text[:600])
    compact = re.sub(r"\s+", "", raw)
    if _REFERENCE_MENTION.search(compact):
        return True
    if re.search(rf"{_CLOSE}|{_SWITCH}|close|quit|exit|switchto|閉じ|閉め|とじ|しめ|終了|切り替|닫|종료|전환", compact, re.I):
        return bool(re.search(rf"(?<![a-z0-9])(?:{_APP}|{_PAGE_NOUN}|{_CHAT_GPT}|browsers|tabs)(?![a-z0-9])", raw, re.I)
                    or re.search(r"browser(?![a-z])|浏览器|标签页?|网页|页面|网站|ブラウザ|サイト|ページ|タブ|브라우저|탭",
                                 compact, re.I))
    if re.search(r"[:\\/]|文件夹|文件名|目录|本地|文件|folder|directory", compact, re.I):
        return False
    return bool(re.search(rf"{_OPEN}|open|play|click|開い|再生|열어|재생", compact, re.I)
                and re.search(rf"{_VIDEO}", compact, re.I)
                and re.search(rf"第|{_NUM}(?:番目|号|번째|个视频|条视频)|번째|[0-9]+(?:st|nd|rd|th)|"
                              rf"video#?[0-9]+|{'|'.join(_EN_ORDINALS)}", compact, re.I))
