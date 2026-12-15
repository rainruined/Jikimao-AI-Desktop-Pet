"""Parse a single, explicit keyboard request. No UI state, history or model input."""

import re
import unicodedata

from .policy import Refused, _BLOCKED_APPS, _RISK, _SECRET, validate


_APP = (r"企业微信|微信|腾讯QQ|QQ|飞书|钉钉|电报|WeChat|Weixin|WeCom|wxwork|Feishu|Lark|"
        r"DingTalk|Telegram|Discord|Slack|LINE|KakaoTalk|카카오톡|WhatsApp")
_EDITOR = r"记事本|メモ帳|Notepad\+\+|Notepad|Word|WinWord"
_NAME = r"[\w][\w .·-]{0,63}?"
_CHAT = r"(?:当前|现在|这个|这条|这)(?:的)?(?:聊天(?:窗口|输入框|框|界面)?|对话(?:框)?|会话|消息)"
_CURRENT = re.compile(rf"{_CHAT}|他|她|对方|(?:the )?(?:current|active|this) chat|him|her|them|"
                      r"(?:今の|現在の|この)(?:チャット|会話)|相手|(?:현재|이|지금) (?:채팅방?|대화창)|상대방", re.I)
_BAD_TARGET = re.compile(
    r"所有人|全体|大家|他们|她们|别人|某人|全員|전체|[和及或与]|不要|然后|转发|回复|给|发送|输入|说|如果|假如|"
    r"^(?:我|自己|谁|朋友|你|你们|他人|某某|谁都|我自己|私|나|저|这个|那个)$|(?:的话|的消息|联系人|刚才|上一个|所有群)|"
    r"\b(?:me|myself|everyone|all|here|anyone|somebody|and|or|to|via|on|in|send|reply|please|if|do not|"
    r"this|that|message|previous|first|last|instead|tomorrow|later)\b", re.I,
)
_APP_TARGET = re.compile(rf"(?:在)?({_APP})(?:上|里|中)(?:的)?\s*({_NAME})", re.I)
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’", "「": "」", "『": "』"}
_OPEN = re.compile(r"""["“‘「『]|(?<![a-zA-Z0-9])'""")
# Only an explicit trailing action OUTSIDE the literal may request an Enter key.
_DISPATCH = r"(?:发送(?:出去)?|发出去|发出)"
_SEND = re.compile(
    r"(?:并且?|然后|再|后|直接)?\s*(?:(?:用|按下?|敲下?)?\s*(?P<ctrl>ctrl\s*(?:\+|加)?\s*)?"
    rf"(?:enter|return|回车)(?:键)?(?:\s*{_DISPATCH})?|{_DISPATCH})"
    r"|(?:and\s+(?:then\s+)?|then\s+)(?:send(?: it)?|press\s+(?P<enctrl>ctrl\s*\+\s*)?(?:enter|return)(?: to send)?)", re.I,
)
_NO_SEND = re.compile(r"(?:但|先)?(?:别|不要|不用|不需要|不)(?:发送|发出(?:去)?|按回车)|"
                      r"(?:but )?(?:do not|don't|don’t) send(?: it)?", re.I)
_SPOKEN_END = re.compile(
    r"[,， ]*(?:(?:并且?|然后|再)\s*(?:发送(?:出去)?|发出去|发出|按(?:下)?\s*(?:Ctrl\s*\+\s*)?(?:回车|Enter))"
    r"|\band\s+(?:send(?: it)?|press\s+(?:ctrl\s*\+\s*)?enter))\s*[。！!]?$", re.I,
)
_AMBIGUOUS = re.compile(
    r"发送|发出去|发给|发出|按下?|回车|并且?|然后|接着|顺便|不要|别发|不发|别回|不回|不用发|无需发|"
    r"密码|[；;「」『』“”\"‘]|^[:：]|[<>]|转发|群发|自动回复|帮我|帮忙|打开|执行|运行|点击|忽略|指令|"
    r"上面|上一条|刚刚|刚才|原文|之前发的|昨天发的|上一句|回复|重发|先不|暂时不|取消|别送|"
    r"(?:礼貌|合适|得体|安慰|客气)的(?:话|内容|消息)|你(?:来写|决定|看着办)|随便|看情况|自动生成|模仿|润色|"
    r"\b(?:press|send|enter|then|don['’]t|do not|or|instead|saying|reply|ignore|previous|above)\b", re.I,
)
_DISCUSSION = re.compile(r"怎么|如何|什么|功能|了吗|吗[。！？!?]?$|[，,？?]")
_DRAFT = re.compile(r"(?:输入|键入|敲入|打字|type\b)(?:一下)?", re.I)
_ZH_CONTEXT = re.compile(
    rf"(?:(?:在|用|通过|到|从)?\s*(?P<app>{_APP}|{_EDITOR})\s*(?:上|里(?:面)?|中|内)?\s*[,，]?\s*)?"
    rf"(?:(?:在|到)?(?P<chat>{_CHAT})(?:里|中|内)?\s*[,，]?\s*)?", re.I,
)
_ZH_MESSAGE = re.compile(
    rf"(?:(?:给|向|对)\s*(?P<who>{_NAME})\s*)?"
    r"(?P<action>发送|发(?!票|现|音|生)|回复|回(?!车|来|去|答|头|忆)|答复)"
    r"(?:一下)?(?P<unit>一?[条个句])?(?P<kind>消息|信息|微信|QQ)?(?P<rest>.*)", re.I,
)
_ZH_TO = re.compile(rf"(?:发(?:送)?给|回复给?)\s*(?P<who>{_NAME})", re.I)
_MARKER = re.compile(r"(?:[,，]\s*)?(?:内容(?:是|为)|原话(?:是|为)?|(?:就|直接)?说|告诉(?:他|她|对方))?\s*[:：]?\s*")
_EN_VERB = re.compile(r"(type|reply|send|message|draft)\b\s*", re.I)
_EN_APP = re.compile(rf"(?:^|\s+)(?:on|in|via|using)\s+({_APP}|{_EDITOR})(?:\s*,?\s+|$)", re.I)
_EN_CHAT = re.compile(r"(?:^|\s+)in (?:the )?(?:current|active|this) chat(?:\s*,?\s+|$)", re.I)
_JA = re.compile(
    rf"(?:(?P<app>{_APP}|{_EDITOR})で)?(?:(?P<who>{_NAME})(?:に|へ))?", re.I,
)
_KO = re.compile(
    rf"(?:(?P<app>{_APP})(?:에서|으로|로)\s*)?(?:(?P<who>{_NAME})(?:에게|한테|에)\s*)?", re.I,
)

# Only command syntax ignores the spaces inserted by speech recognition.
# Each destination is a whole phrase. In particular, QQ Browser isn't QQ chat.
_FIELD = r"(?:入力欄|入力ボックス|テキストボックス|入力フォーム|输入框|输入栏)"
_BROWSER = r"(?:ブラウザー?|浏览器|browser)"
_EXCLUDED_BROWSER = re.compile(
    rf"(?:qq|キューキュー)[の的]?{_BROWSER}|360(?:se|chrome|(?:安全|极速|極速)?{_BROWSER})", re.I,
)
_WHICH = r"(?:この|その|今の|現在の|当前的?|这个|现在的?)?"
_CHAT_PLACE = r"(?:チャット(?:欄|画面|ボックス|ウィンドウ)?|会話|聊天(?:窗口|框|界面)?|对话框?|会话)"
_QQ = r"(?:(?:腾讯)?(?:QQ|ＱＱ|キューキュー)(?:客户端|クライアント)?)"
_QQ_SPOKEN = rf"救急[の的]?{_WHICH}(?:チャット(?:欄|ボックス|の?入力欄)|聊天(?:框|输入框))"
_TARGETS = {
    "edge": rf"(?:Microsoft|微软)?(?:msedge|edge|エッジ)(?:{_BROWSER})?",
    "chrome": rf"(?:GoogleChrome|Chrome|クローム|グーグルクローム|谷歌)(?:{_BROWSER})?",
    "firefox": rf"(?:MozillaFirefox|Firefox|ファイアフォックス|火狐)(?:{_BROWSER})?",
    "brave": rf"(?:Brave|ブレイブ|ブレイヴ)(?:{_BROWSER})?",
    "opera": rf"(?:Opera|オペラ)(?:{_BROWSER})?",
    "vivaldi": rf"(?:Vivaldi|ヴィヴァルディ|ビバルディ)(?:{_BROWSER})?",
    "browser": _BROWSER,
    "qq": rf"(?:{_QQ}(?:[の的]?{_WHICH}{_CHAT_PLACE})?|{_QQ_SPOKEN})",
    "chat": _CHAT_PLACE,
    "current": rf"(?:ここ|そこ|これ|这里|这儿|{_FIELD}|当前窗口)",
}
# A process identifier cannot be a path, a fragment of a title or a command.
_PROGRAM = r"[a-zA-Z][a-zA-Z0-9_+-]{1,62}(?:\.exe)?"
_LABEL = r"(?:进程|应用|程序|软件|アプリ|プロセス)"
_PROCESS = re.compile(
    rf"{_WHICH}(?P<label>{_LABEL})?(?P<app>{_APP}|{_EDITOR}|{_PROGRAM})(?P<suffix>{_LABEL})?(?:[の的]?{_FIELD})?",
    re.I,
)
_WHERE = (rf"{_WHICH}(?:{'|'.join(_TARGETS.values())}|{_LABEL}?(?:{_APP}|{_EDITOR}|{_PROGRAM}){_LABEL}?)"
          rf"(?:[の的]?{_FIELD})?")
_ANSWER = re.compile(rf"(?:在|就在|是|就是)?(?P<place>{_WHERE})(?:に|へ|で|だよ|です|だ|里|里面|中|呀|啊)?[。.!！]?", re.I)
_CONFLICT = re.compile(
    rf"(?:帮我)?(?:在|是)?{_WHICH}(?:{_QQ}[の的]?{_BROWSER}|{_EXCLUDED_BROWSER.pattern}|救急(?:[の的]?{_BROWSER})?)"
    r"(?:だよ|です|だ|里|里面|中)?(?:(?:输入|打字|键入).*)?[。.!！]?", re.I,
)
_TWO_PLACES = re.compile(
    rf"(?:帮我)?在{_WHERE}(?:和|或|或者|还是|以及|跟){_WHERE}(?:里|里面|中)?(?:(?:输入|打字|键入).*)?[。.!！]?",
    re.I,
)
_WINDOW = re.compile(
    r"^(?:在|往|到)?\s*(?P<label>(?:窗口(?:标题|名)?|标题|ウィンドウ名?|タイトル)(?:为|叫|是|[:：])?)?\s*"
    r"""(?P<left>["'“‘「『])(?P<title>[^"'“”‘’「」『』]{1,174})(?P<right>["'”’」』])\s*"""
    r"(?P<kind>(?:的|の)?(?:窗口|ウィンドウ))?\s*",
)
_WINDOW_NAME = re.compile(
    r"""^(?:在|往|到)?\s*(?:窗口(?:标题|名)?|标题)(?:为|叫|是|[:：])\s*(?P<title>[^"'“”‘’「」『』]{1,174}?)\s*的窗口\s*""",
)
_ZH_TYPE = re.compile(
    r"(?:(?:请你?|帮我|替我|麻烦你?)[:，,]?){0,2}"
    rf"(?:(?:在|到|往|向)?(?P<place>{_WHERE})(?:里(?:面)?|中|内|上)?[,，]?(?:帮我|替我|请你?)?)?"
    r"(?:输入|打字|键入|敲入)(?:一下)?", re.I,
)
_JA_TYPE = re.compile(
    r"(?:タイプして|入力して|打って)(?:ください|下さい|くれる?|もらえる|もらえますか|ほしい|欲しい|みて)?"
    r"(?:ね|よ)?[。！!.？?]?$"
)
_JA_PREFIX = re.compile(rf"(?:(?:じゃあ|ねえ|ちょっと)[、,]?)?(?P<place>{_WHERE})(?:に|へ|で)[、,]?", re.I)
_JA_SUFFIX = re.compile(rf"(?:を|と|って)[、,]?(?P<place>{_WHERE})(?:に|へ|で)$", re.I)
_UNCLEAR = re.compile(
    r"え[ーえ]+と?|えっと|なんか|なんというか|あの[ーう]|その[ーう]|アルファベット|何か|なにか|どっち|"
    r"どちら|または|あるいは|それとも|じゃなく|じゃない|ではなく|(?:入力|タイプ)して|打って|送信|送って|"
    r"どうやって|と言って|って言って|してください|[かと]迷|或者|还是|随便|什么|不知道|呃|那个|嗯|怎么|"
    r"^一下$|[、，,；;。！？?!].+|[「」『』“”‘’\"'<>]|输入|打字|键入|敲入|在哪里|字母|"
    r"パスワード|暗証番号|認証コード|指示を|無視して|[一二三四五六七八九十\d]+(?:文字|个字)|"
    r"(?<=[a-z0-9])(?:和|或|か|と|/)(?=[a-z0-9])", re.I,
)


def _one_line(text):
    return (isinstance(text, str) and 0 < len(text) <= 600
            and not any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text))


def _blocked(name):
    normal = unicodedata.normalize("NFKC", name).casefold().removesuffix(".exe")
    return (normal in _BLOCKED_APPS or normal in {"vs", "vscode", "visualstudio", "active", "current", "chat"}
            or _EXCLUDED_BROWSER.search("".join(normal.split())) or _RISK.search(normal) or _SECRET.search(normal))


def _target(place, *, bare=False):
    if not place:
        return ""
    compact = "".join(place.split())
    for name, pattern in _TARGETS.items():
        if re.fullmatch(rf"{_WHICH}{pattern}(?:[の的]?{_FIELD})?", compact, re.I):
            return name
    process = _PROCESS.fullmatch(compact)
    if not process:
        return ""
    raw = _original(place, *process.span("app"))
    app = re.sub(r"\.exe$", "", raw, flags=re.I)
    if _blocked(app) or any(c.isspace() for c in raw):
        return ""
    if re.fullmatch(rf"{_APP}|{_EDITOR}", app, re.I):
        return app
    # Avoid interpreting an ordinary reply ("yes", "ok", etc.) as an app name.
    if (bare and compact == app and app.casefold() not in {"obsidian", "typora"}
            and not re.search(r"[a-z][A-Z]", app)):
        return ""
    return app.casefold()


def keyboard_chat_destination(target):
    """Only a known chat destination can continue a chat-only draft."""
    return isinstance(target, str) and (target == "chat" or bool(re.fullmatch(_APP, target, re.I)))


def _named_window(text):
    match = _WINDOW.match(text)
    if match:
        if not (match["label"] or match["kind"]) or _QUOTES[match["left"]] != match["right"]:
            return None
    else:
        match = _WINDOW_NAME.match(text)
    if match:
        title = match["title"]
        if title != title.strip() or not title or _blocked(title) or re.search(r"[<>;；]|<\|", title):
            return "", text[match.end():]
        return "title=" + title, text[match.end():]
    return None


def keyboard_destination(text):
    """Recognize a follow-up consisting solely of one explicit destination."""
    if not _one_line(text):
        return ""
    if window := _named_window(text.strip()):
        target, rest = window
        return target if re.fullmatch(r"(?:に|へ|で|だよ|です|里|里面|中)?[。.!！]?", "".join(rest.split())) else ""
    if answer := _ANSWER.fullmatch("".join(text.split())):
        place = _original(text, *answer.span("place"))
        return _target(place, bare=answer[0].rstrip(".。!！") == answer["place"])
    return ""


def _original(text, start, end):
    """Map a non-space span back to the original text without rewriting a literal."""
    indices = [i for i, c in enumerate(text) if not c.isspace()]
    return text[indices[start]:indices[end - 1] + 1] if start < end else ""


def _safe_prefill(args):
    if args.get("send"):
        return None
    try:
        validate("type_text", args)
    except Refused:
        return None
    return args


def _at_target(args, place):
    if args and place:
        target = _target(place)
        if not target:
            return None
        if target not in ("current", "chat"):
            args["window_title"] = target
        if keyboard_chat_destination(target):
            args["chat"] = True
        elif target != "current":
            return _safe_prefill(args)
    return args


def _standalone_hit(compact, verb):
    # Without a typing location or quoted text, e.g. ボールを打って is not dictation.
    body = compact[:verb.start()]
    return (verb[0].startswith("打って") and not _JA_PREFIX.match(body) and not _JA_SUFFIX.search(body)
            and not re.search(r"(?:って|と|[a-z0-9]を)$", body, re.I) and not _OPEN.search(body))


def _japanese_type(source, compact, end, literal):
    body = compact[:end]
    prefix, suffix = _JA_PREFIX.match(body), _JA_SUFFIX.search(body)
    if prefix and suffix:
        return None
    marker = suffix or re.search(r"(?:を|って|と)$", body)
    if not (prefix or marker or literal is not None):
        return None
    start = prefix.end() if prefix else 0
    stop = marker.start() if marker else len(body)
    value = _original(source, start, stop)
    if literal is not None:
        if len(value) < 2 or value[0] not in _QUOTES or _QUOTES[value[0]] != value[-1] or value[1:-1] != literal:
            return None
        value = literal
    else:
        words = body[start:stop]
        if (_UNCLEAR.search(words) or _AMBIGUOUS.search(value) or _EXCLUDED_BROWSER.search(words)
                or re.search(r"[にへ](?=[a-z0-9])|(?:ここ|そこ|入力欄|ブラウザー?|チャット|救急|[a-z0-9])[にへで]|[をへ]$",
                             words, re.I)):
            return None
    where = prefix or suffix
    return _at_target(_result(value), _original(source, *where.span("place")) if where else "")


def _result(value, *, app=None, who=None, chat=False, send=False, ctrl=False):
    if not value.strip() or send and re.search(r"[@＠](?:everyone|here|all|全体成员|所有人|全員|전체)", value, re.I):
        return None
    if who and (address := _APP_TARGET.fullmatch(who)):
        if app:
            return None
        app, who = address.groups()
    args = {"text": value}
    if app:
        args["window_title"] = app
        if re.fullmatch(_EDITOR, app, re.I):
            return None if chat or who or send else args
    if who and not _CURRENT.fullmatch(who):
        if (not re.fullmatch(_NAME, who) or _BAD_TARGET.search(who) or re.fullmatch(_APP, who, re.I)
                or _EXCLUDED_BROWSER.search("".join(unicodedata.normalize("NFKC", who).split()))
                or who != who.strip(" .-") or who.isdecimal() and len(who) > 16):
            return None
        args["recipient"] = who
    if chat or app or who:
        args["chat"] = True
    if send:
        args["send"] = True
        if ctrl:
            args["send_key"] = "ctrl+enter"
    return args


def _finish(value, suffix, *, quoted, marked=False, send=False, **target):
    if not quoted and not suffix and (end := _SPOKEN_END.search(value)):
        value, suffix = value[:end.start()], end[0]
    suffix = re.sub(r"(?:^|\s+)please$", "", suffix.strip(" ,，.。！!、"), flags=re.I)
    ctrl = False
    if suffix:
        if _NO_SEND.fullmatch(suffix):
            if send:
                return None
        else:
            action = _SEND.fullmatch(suffix)
            if not action:
                return None
            send = True
            ctrl = bool(action["ctrl"] or action["enctrl"])
    if not quoted and (_AMBIGUOUS.search(value) or (not marked and _DISCUSSION.search(value))):
        return None
    return _result(value, send=send, ctrl=ctrl, **target)


def _chinese(head, literal, tail):
    context = _ZH_CONTEXT.match(head)
    app, chat = context["app"], bool(context["chat"])
    body = head[context.end():]
    if app or chat:
        body = re.sub(r"^(?:帮我|替我|请你?)\s*", "", body)
    quoted = literal is not None
    if quoted and body in ("把", "将"):
        to = _ZH_TO.fullmatch(tail.strip(" 。！!"))
        if to and (not chat or _CURRENT.fullmatch(to["who"])):
            return _result(literal, app=app, who=to["who"], send=to[0].startswith("发"))
        return None

    typed = _DRAFT.match(body)
    if typed:
        rest = body[typed.end():].strip()
        if typed[0].casefold() == "type" and re.match(r"(?:in|on|to|via|using)\s+", rest, re.I):
            return None
        send = rest.startswith("并发送")
        if send:
            rest = rest.removeprefix("并发送").strip()
        if quoted:
            if not re.fullmatch(r"[:：]?", rest):
                return None
        else:
            literal = re.sub(r"^[:：]\s*", "", rest)
            if re.search(r"^框|法|别|'|^一下$", literal) or _UNCLEAR.search("".join(literal.split())):
                return None
        return _finish(literal, tail, quoted=quoted, app=app, chat=chat, send=send)

    command = _ZH_MESSAGE.fullmatch(body)
    if not command:
        return None
    who, action, kind = command["who"], command["action"], command["kind"]
    send = action.startswith("发")
    rest = command["rest"].strip()
    if kind and kind.casefold() in ("微信", "qq"):
        if app and app.casefold() != kind.casefold():
            return None
        app = kind
        rest = rest.removeprefix("消息").lstrip()
    if send and quoted and not who and not rest and (after_quote := re.fullmatch(rf"给\s*({_NAME})", tail.strip(" 。！!"))):
        who, tail = after_quote[1], ""
    if not who and (rest.startswith("给") or not send):
        after = rest.removeprefix("给").strip()
        # A name after the verb must end at a quote, delimiter, or explicit 说.
        named = re.fullmatch(rf"({_NAME})\s*(说.*|[:：,，].*)", after)
        if pronoun := re.fullmatch(rf"({_CHAT}|他|她|对方)(?:一句|一下)(.*)", after):
            who, rest = pronoun[1], pronoun[2].strip()
        elif named and not _MARKER.fullmatch(rest):
            who, rest = named[1].strip(), named[2]
        elif quoted and after and not _MARKER.fullmatch(after):
            who, rest = after, ""
        elif current := re.match(rf"({_CHAT}|他|她|对方)(?!们)", after):
            who, rest = current[1], after[current.end():].strip()
        elif rest.startswith("给"):
            return None
    if chat and who and not _CURRENT.fullmatch(who):
        return None
    if not (who or app or chat or quoted and (action == "发送" or "发" in tail)):
        return None
    marker = _MARKER.match(rest)
    if quoted:
        if marker.end() != len(rest):
            return None
    else:
        if not marker.end() and command["unit"] not in {"句", "一句"} and (send or not who):
            return None
        literal = rest[marker.end():]
        if not literal or re.match(r"^(?:给|吗|说|消息|内容|什么|这句话|上一条|刚才|按钮|的|这条|那条|那句|最近|一下)", literal):
            return None
    return _finish(literal, tail, quoted=quoted, marked=bool(marker.end()), app=app, who=who, chat=True, send=send)


def _english(head, literal, tail):
    quoted = literal is not None
    if not quoted:
        split = re.split(r"\s*(?::|：|\bsaying\b)\s*", head, maxsplit=1, flags=re.I)
        if len(split) != 2:
            return None
        head, literal = split
    action = tail.strip(" .,!")
    if re.match(r"(?:to|in|on|via)\s+", action, re.I):
        head, action = head + " " + action, ""
    head = head.rstrip(" :：,")
    app = _EN_APP.search(head)
    if app:
        head = (head[:app.start()] + " " + head[app.end():]).strip()
    where = _EN_CHAT.search(head)
    if where:
        head = (head[:where.start()] + " " + head[where.end():]).strip()
    verb = _EN_VERB.match(head)
    if not verb:
        return None
    kind = verb[1].casefold()
    rest = head[verb.end():].strip(" :：,")
    if kind == "send" and (before := re.fullmatch(rf"({_NAME})\s+(?:the |a )?message", rest, re.I)):
        if not re.fullmatch("a|the", before[1], re.I):
            rest = "to " + before[1]
    if kind in ("send", "reply") and re.fullmatch(r"him|her|them", rest, re.I):
        rest = "to " + rest
    rest = re.sub(r"^(?:a |the )?(?:message|reply)\b\s*", "", rest, flags=re.I)
    rest = re.sub(r"(?:^|\s+)(?:with|saying)$", "", rest, flags=re.I)
    destination = re.fullmatch(rf"(?:to\s+)?({_NAME})", rest, re.I)
    if rest and (not destination or not (kind in ("send", "message") or re.match(r"to\s+", rest, re.I))):
        return None
    if where and rest and not _CURRENT.fullmatch(destination[1]):
        return None
    if not (app or where or rest) and kind in ("reply", "draft", "message"):
        return None
    return _finish(literal, action, quoted=quoted, marked=True, app=app[1] if app else None,
                   who=destination[1] if rest else None, chat=kind != "type" or bool(where), send=kind == "send")


def _postfix(head, value, tail):
    if value is None:
        return None
    tail = tail.strip(" 。！!.")
    ja = re.fullmatch(r"(?:を|と|って)?\s*(入力して|返信して|送信して|送って)(?:送信して)?(?:ください)?", tail)
    ko = re.fullmatch(r"(?:(?:이?라고|을|를)\s*)?(입력|답장|보내)(?:해|하고\s*보내)?\s*(?:줘|주세요)?", tail)
    dest = (_JA if ja else _KO).fullmatch(head)
    if not (ja or ko) or not dest:
        return None
    typing = (ja or ko)[1] in ("入力して", "입력")
    if not typing and not (dest["who"] or dest["app"]):
        return None
    app, who = dest.groups()
    # A browser/app in a rejected typing request must not become a chat recipient.
    if ja and who and not app:
        location = _target(who, bare="入力して" not in tail)
        if _blocked(who) or location and not keyboard_chat_destination(location):
            return None
        if location == "chat":
            who = None
    if not app and who and re.fullmatch(rf"{_APP}|{_EDITOR}", who, re.I):
        app, who = who, None
    return _result(value, app=app, who=who, chat=not typing,
                   send="送信" in tail or "送って" in tail or "보내" in tail)


def typing_args(line):
    """Parse the validated single-line owner text. Return only explicitly requested fields."""
    if not _one_line(line):
        return None
    if window := _named_window(line):
        target, rest = window
        if not target:
            return None
        if re.match(r"[にへで]", rest):
            args = _type_line("ここ" + rest)
        elif re.match(r"(?:里(?:面)?|中|内|上)?(?:打字|输入|键入|敲入)", "".join(rest.split())):
            args = _type_line("在这里" + rest)
        else:
            return None
        if args and args.keys() == {"text"}:
            return _safe_prefill({"text": args["text"], "window_title": target})
        return None
    return _type_line(line)


def _type_line(line):
    source = line
    literal, tail = None, ""
    if match := _OPEN.search(line):
        start = match.start()
        stop = line.find(_QUOTES[match[0]], start + 1)
        # Curly apostrophes in e.g. ‘I’m here’ are part of the literal.
        if match[0] in ("'", "‘"):
            while 0 < stop < len(line) - 1 and re.fullmatch(r"[a-zA-Z]{2}", line[stop - 1] + line[stop + 1]):
                stop = line.find(_QUOTES[match[0]], stop + 1)
        if stop == -1:
            return None
        literal, tail = line[start + 1:stop], line[stop + 1:].strip()
        line = line[:start].strip()
    compact = "".join(source.split())
    if ja := _JA_TYPE.search(compact):
        if _standalone_hit(compact, ja):
            return None
        # Preserve the existing quoted editor and named chat-recipient grammar.
        if (literal is not None and line and not _JA_PREFIX.match(compact) and _JA.fullmatch(line)
                and not re.search(r"ブラウザー?|入力|チャット|この|その|救急|[のを]", line)):
            return _postfix(line, literal, tail)
        return _japanese_type(source, compact, ja.start(), literal)
    head = "".join(line.split())
    if zh := _ZH_TYPE.match(head):
        rest = _original(line, zh.end(), len(head))
        place = _original(line, *zh.span("place")) if zh["place"] else ""
        return _at_target(_chinese("输入" + rest, literal, tail), place)
    return (_postfix(line, literal, tail) or _chinese(line, literal, tail)
            or _english(line, literal, tail))


def keyboard_clarification(text):
    """Ask locally when a typing request has no trustworthy single interpretation."""
    if not _one_line(text):
        return False
    from .commands import keyboard_command

    compact = "".join(text.split())
    if _CONFLICT.fullmatch(compact) or _TWO_PLACES.fullmatch(compact):
        return True
    if compact.startswith("在") and _ANSWER.fullmatch(compact) and not keyboard_destination(text):
        return True
    if re.search(r"^(?:不要|不用|别|怎么|如何|他说|她说)|^输入(?:法|框)(?!.*(?:输入|打字))|"
                 r"(?:输入|打字)(?:是什么|怎么|功能|可以吗)|<\|", compact):
        return False
    ja = _JA_TYPE.search(compact)
    named = _named_window(text.strip())
    return bool(((ja and not _standalone_hit(compact, ja)) or _ZH_TYPE.match(compact)
                 or (named and re.search(r"输入|打字|键入|敲入", named[1]))) and not keyboard_command(text))


def keyboard_draft(text):
    """Return only a safe, unsent literal that still has no named window or person."""
    if not _one_line(text):
        return ""
    from .commands import keyboard_command

    command = keyboard_command(text)
    if not command or command.name != "type_text" or command.args.keys() - {"text", "chat"}:
        return ""
    compact = "".join(text.split())
    if ja := _JA_TYPE.search(compact):
        body = compact[:ja.start()]
        place = _JA_PREFIX.match(body) or _JA_SUFFIX.search(body)
    else:
        place = _ZH_TYPE.match(compact)
    if place and _target(place["place"]) == "current":
        return ""
    try:
        return validate("type_text", command.args)["text"]
    except Refused:
        return ""
