"""Local screen controls for the current user turn, independent of model/tool availability."""
import re
import unicodedata

_WATCH_STOP = re.compile(
    r"(?:(?:请|麻烦|你|帮我|先|我们|咱们|可以)*"
    r"(?:(?:停止|结束|关闭|关掉|退出|暂停)(?:一起看(?:番|视频)?|视频陪看|看番|看屏|观看屏幕|屏幕共享|共享屏幕)(?:模式|功能)?"
    r"|(?:别|不要|不用|不)(?:再|继续)?(?:一起)?看(?:番|屏幕|动画|视频)?)(?:了|吧|啦|好吗|了吧)?"
    r"|(?:画面共有|一緒に見るの)を?やめて|stop (?:watching|sharing (?:my )?screen))", re.I,
)
# A joint invitation supplies both the action and its object. SenseVoice
# sometimes hears 番 as 翻 or 个 as 各. Accept these only inside the invitation.
_MEDIA_ZH = r"(?:番剧?|新番|动漫|动画片?|视频|电影|电视剧|剧|这一集|下一集|《[^》]{1,40}》)"
_WATCH_START = re.compile(
    r"(?:请|麻烦|能不能|可以|现在|我们|咱们|咱俩|来|你|跟我|和我|陪我|帮我|想让你|开始|打开|开启|继续|要不要){0,8}"
    r"(?:一起(?:来)?(?:继续|再)?看(?:看|个|一下|一会儿?|一部|一集|一段|这部|这个)?"
    r"(?:" + _MEDIA_ZH + r"|翻|各番|屏幕|我的屏幕)?"
    r"|看(?:看|一下|下)?(?:我的?|这个)?屏幕|看屏|看番模式|屏幕共享|共享(?:我的)?屏幕)"
    r"(?:模式|功能)?(?:吧|呀|啦|呗|好吗|好不好|吗|好嘛|可以吗)?"
    r"|(?:请你?|来)?陪我看(?:个|一下|一会儿?|一部|一集)?" + _MEDIA_ZH + r"(?:吗|吧|好不好|好吗)?"
    r"|(?:我们|咱们|来|继续|开始){0,3}看(?:个|一集|一部)?(?:番剧?|新番|动漫|动画片?)(?:吧|呗|好吗|好不好)"
    r"|(?:please )?(?:watch (?:this )?with me|look at my screen|let['’]s watch (?:anime|this|a movie|a video|this video)(?: together)?)", re.I,
)


# Keep the whole utterance anchored. Only a direct request can have a follow-up
# question about the current frame. Never search chat history or a screen for it.
_WATCH_PREFIX = r"(?:请|麻烦|你|帮我|给我|替我|现在|先|来|可以|能不能|快|再|自己|直接|我想让你|让你|试着|能|可不可以|自动|能否|一起|帮忙|帮我来|我想请你|重新|一下|还|就|顺便|试试){0,8}"
_SCREEN_NOUN = r"(?:(?:我|你|咱们)的?(?:(?:现在|当前|这边)的?)?|这个|当前的?|现在的?)?(?:电脑|桌面|显示器)?(?:屏幕|螢幕|屏幕画面)"
_LOOK = re.compile(
    _WATCH_PREFIX + r"(?:看(?:看|一看|一下子?|下|一眼|一会儿?)?|瞅(?:瞅|一眼|一下)?|瞧(?:瞧|一眼|一下)?|观察(?:一下)?|观看|查看(?:一下)?|盯一下)"
    + _SCREEN_NOUN
    + r"(?:上面?|里面?|中|的里|的)?(?:的)?(?:呀|啊|吧|呗|一下|啦|嘛|喵|好吗|可以吗|吗|呢|好不好)?"
    r"(?:[，,。:：、 ]*(?:(?:然后|并|告诉我|帮我|你|再|现在|我|这|那|这里|上面|里面|画面|猜猜|说说|一下|正){0,10}"
    r"(?:是什么|有什么|有啥|是啥|是谁|这是谁|看[到见](?:了)?什么|在(?:干|做|看|玩|放|播)什么|"
    r"在干嘛|显示|写着|写的|内容|画面|东西|报错|错误|问题|代码|这个|这是什么|这部|这张|这个人|"
    r"帮我看看|分析|描述|读一下|看看|能看到|能看见|怎么回事|哪里|哪一|怎么|这部番|人物|角色|游戏|视频|动画|番剧|能不能看|看得见).{0,64}))?"
)
_NOT_NOW = re.compile(r"不要|不需要|不想|不准|不许|不用|别再|别看|别开|不要开|取消|没让|禁止|不可以|先不|等会|之后再|下次再|明天再|别打开|别自动|不要自动|要是|如果|先别|别共享|别启动")


# The renderer calls this feature "看屏幕", while people also say "打开屏幕".
# Keep verbs bound to a specific target. Never treat arbitrary text containing
# "屏幕" (quoted commands, app names, pasted instructions) as an invitation.
_SCREEN_TARGET = (
    r"(?:(?:看|观看|查看|共享|分享|看一下|一起看)?"
    r"(?:(?:我|你|咱们)的?)?(?:(?:现在|当前|这边|这个)的?)?"
    r"(?:电脑|桌面|显示器)?(?:屏幕|螢幕)(?:共享|分享|观看|查看|画面|捕获)?"
    r"|看屏|一起看(?:番|视频)?|视频陪看|看番|共享桌面|桌面共享|一起观看)(?:(?:的|这个|那个)?(?:模式|功能|开关))?"
)
_ON = r"(?:打开|开启|启动|开始|继续|恢复|开起来|开)"
_OFF = r"(?:关闭|关掉|关上|停掉|结束|退出|暂停|停止|取消|断开|关|停)"
_END = r"(?:一下|下|起来)?(?:了|吧|啊|呢|呀|呗|啦|嘛|吗|喵|好吗|好不|好不好|行吗|可以吗|行不行){0,3}"
_SCREEN_ON = re.compile(
    _WATCH_PREFIX + r"(?:" + _ON + r"(?:一下|下)?(?:你的?|这个)?"
    + _SCREEN_TARGET + r"|(?:把|将)?" + _SCREEN_TARGET + r"(?:给我|给|先)?" + _ON + r")"
    r"(?:让你看|看一看|看一下|看看|看下|看一眼|一起看)?"
    r"(?:(?:然后|再)?(?:告诉我|帮我)?(?:看一下|看看|看下|说说)?(?:我|你|现在|上面|里面|屏幕上|这个){0,4}"
    r"(?:是什么|是啥|有什么|有啥|看到了什么|看见了什么|在(?:干|看|玩|做|放|播)(?:什么|啥|嘛)).{0,40})?"
    + _END
)
_SCREEN_OFF = re.compile(
    _WATCH_PREFIX + r"(?:" + _OFF + r"(?:一下|下)?(?:你的?|这个)?" + _SCREEN_TARGET
    + r"|(?:把|将)?" + _SCREEN_TARGET + r"(?:给我|给|先|暂时|可以|赶紧|直接)?"
    + _OFF + r"|(?:不用|不要|别|不需要|不必|先不|不)(?:再|继续)?(?:盯着|看着|观看|看|共享|看了)" + _SCREEN_TARGET + r")"
    + _END
)
_CHECK_VIEW = re.compile(
    _WATCH_PREFIX + r"(?:(?:能|可以)?(?:看到|看见|看得到|看得见|瞧见)" + _SCREEN_TARGET
    + r"(?:上|上面|里面)?(?:的?(?:内容|东西|字|画面))?(?:了?吗|没|没有|了吗|么|嘛|不|了没)"
    + r"|(?:看一看|看看|看一下|看下|瞅一眼|看一眼)(?:我|我现在|现在我)(?:在电脑上|正在|在)"
    r"(?:干嘛|干什么|做什么|看什么|玩什么|干啥|做啥|看啥|玩啥)" + _END + r")"
)
_DISCUSS_SCREEN = re.compile(
    r"如果|假如|要是|怎么(?:才|能|才能)?(?:打开|关闭|开启)|没让|能否实现|功能怎么|什么意思|"
    r"^(?:我说|你说|[他她]说|上次|之前|以前|为什么|怎么|如何)|(?:不要|别|不用|禁止|不准|不许|不想)(?:帮我|给我|再|去|自动|把)*(?:关|停|取消|结束|关闭|断开)"
)


_ADDRESS = re.compile(
    r"(?:喂|嘿|诶|哎|嗯|那个|好啦|那你|那就|好啊|好的|好吧|好了|行了|行吧|"
    r"[极吉集及机][其奇器琪]猫|大猫|gemini[- ]?(?:chan|ちゃん|酱|娘)?|猫猫|猫娘|小猫|吉米尼|杰米尼|"
    r"そうですね|そうだね|はい|うん|ええと|えっと|あのね?|じゃあ?さ?|それじゃあ?|さて|よし|では)"
    r"[，,、。.!！… ]*", re.I,
)


def _normalize(text, *, keep_breaks=False):
    # Preserve sentence boundaries and the original transcript for the model.
    # Only strip known forms of address, never search arbitrary preceding clauses.
    clean = unicodedata.normalize("NFKC", text).strip()
    clean = re.sub(r"^(?:<\|[\w-]+\|>\s*)+", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" \t。！？!?.,，～~…")
    clean = re.sub(r"(?<=[\u3040-\u30ff\u3400-\u9fff]) +(?=[\u3040-\u30ff\u3400-\u9fff])", "", clean)
    clean = re.sub(r" *[,、] *", "、" if keep_breaks else "", clean)
    while match := _ADDRESS.match(clean):
        clean = clean[match.end():]
    return clean


# Unqualified invitations are commands only when no other visual input was sent.
# Keep short ordinary replies ("我看看", "見てる", "I see") out of this path.
_INVITE = re.compile(
    r"(?:(?:请|麻烦|能不能|可以|能|快|那|来|现在|先|再|过来|帮忙|给我|帮我|你|替我){1,6}"
    r"(?:看看|看一看|看一下|看下|看一眼|瞅瞅|瞧瞧|瞅一眼|瞧一下)(?:这个|这里|这边)?|快看|帮我瞅一下)" + _END
    + r"|(?:(?:can|could|would|will) you )?(?:please )?(?:take a look|have a look|look at this|check this out)"
    r"(?: for me| please)?", re.I,
)
_JA_LEAD = r"(?:もしもし|ねえ?|ねぇ|あのね?|あのさ|ちょっと|じゃあ?|じゃあさ|まあ|うん|今|今から|とりあえず|一応|いちおう|お願い|もう|それじゃ|そっちで|そっちから|自分で|ほら){0,6}"
_JA_VIEW = r"(?:(?:私|わたし|僕|ぼく|俺|おれ|こっち|うち|こちら|今|パソコン|PC)の){0,2}画面(?:の方|のほう)?(?:を|は|も)?"
_JA_ASK = r"(?:て(?:みて|て|いて|おいて)?|といて)(?:くれ(?:る|ない|ませんか|たら助かる)?|ください|下さい|もらえ(?:る|ない|ますか)|ほしい|欲しい|ちょうだい)?(?:よ|ね|な|よね|よな|かな|かい|ってば|お願い)?"
_JA_LOOK = r"(?:見|み|観)" + _JA_ASK
_JA_MEDIA = r"(?:この|次の|あの)?(?:アニメ|動画|映画|ドラマ|番組|画面|続き)(?:を|も)?"
_JOINT = r"(?:一緒に|いっしょに)"
_JA_WATCH = re.compile(
    _JA_LEAD + r"(?:" + _JOINT + r"(?:" + _JA_MEDIA + r")?|" + _JA_MEDIA + r"(?:" + _JOINT + r")?)"
    r"(?:見|観|み)(?:よう(?:よ|ね|か|よね)?|よっか|ましょうか?|ませんか|て(?:くれる|ください)?)"
)
_JA_ON = re.compile(
    _JA_LEAD + r"(?:" + _JA_VIEW + _JA_LEAD + _JA_LOOK
    + r"|(?:画面共有|画面シェア|画面の共有|画面を見る機能)を?(?:し|始め|オンにし|開始し|開い|つけ)" + _JA_ASK
    + r"|(?:画面共有|一緒に見る)(?:の)?ボタンを?押し" + _JA_ASK + r")"
)
_JA_INVITE = re.compile(_JA_LEAD + r"(?:これ|こっち|ここ|こちら)?(?:を|も)?" + _JA_LOOK)
_JA_OFF = re.compile(
    _JA_LEAD + r"(?:(?:画面共有|画面の共有|画面シェア|一緒に見るの|画面(?:を)?(?:見る|見てる|観る)の)(?:を|は)?"
    r"(?:もう)?(?:やめ|止め|切っ|オフにし|停止し|終了し|閉じ|閉め)" + _JA_ASK
    + r"|" + _JA_VIEW + r"(?:もう)?(?:(?:見|み|観)ないで(?:くれ|ください|ほしい|下さい)?(?:よ|ね)?|見なくて(?:も)?いい(?:よ)?|閉じて|消して))"
)
_STOP_ACTIVE = re.compile(
    _JA_LEAD + r"(?:(?:見るの|見てるの)を?(?:やめて|止めて)(?:くれ|ください)?|見なくて(?:も)?いい(?:よ)?|見ないで(?:ね|ください|くれ)?)"
    r"|(?:你|现在|先|可以|好了|已经|暂时|行了){0,3}(?:不用看|别看|别再看|不用再看|别盯着|不用继续看|关了吧|关掉吧|关掉看屏幕)" + _END
    + r"|(?:please )?(?:stop watching|stop looking|stop sharing|look away)(?: now| please)?", re.I,
)
_CONTROL_BUTTON = re.compile(
    _WATCH_PREFIX + r"(?:自己|亲自|来)?(?:点|点击|按|按下|戳)(?:一下|下)?(?:那个|这个)?"
    + _SCREEN_TARGET + r"(?:的)?(?:按钮|按键|键|开关)?" + _END
)

# A sign-off is meaningful only in an existing watch session. Parse a sequence
# of complete closing phrases and optional farewells, including ASR output that
# lost sentence separators. A bare goodnight, plot discussion or unrelated
# activity ending never supplies the required closing phrase.
_WRAP_UP = re.compile(
    r"(?:咱们|我们|我|那|那就|今天|今晚|这次|这集|就|先){0,5}"
    r"(?:(?:看|停)?到这(?:里|儿)?|到此为止|不看了|别看了|不用看了)(?:了|吧|啦|啊|喽|咯|好了){0,2}"
    r"|(?:今日は|今日のところは|今夜は|今回は|見るのは|アニメは|そろそろ|もう|ひとまず|一旦|これで|ここで|この辺で){0,4}"
    r"(?:(?:ここまで|この辺)(?:にしようか?|にしましょうか?|にする|にします|でいい|だ|です)?|"
    r"おしまい(?:にしよう|にします|だ|です)?|終わり(?:にしよう|にします|だ|です)?|終わろう)"
    r"(?:ね|よね|よ|な)?"
)
_FAREWELL = re.compile(
    r"(?:晚安|拜拜|再见|谢谢(?:你|啦)?|(?:我|咱们|我们)?(?:也|先|要|该|去|准备){0,3}睡觉?了[啊哈哦]?|"
    r"(?:明天|下次|改天|明晚)(?:再|接着|继续){1,2}看?吧?|"
    r"おやすみ(?:なさい)?|おやみ|また明日|ありがとう|お疲れさま|"
    r"(?:私|僕|俺|わたし|ぼく)?は?(?:そろそろ|先に|もう){0,2}寝(?:ます|る|ようか?)(?:よ|ね|わ)?)"
)


def _wrap_up(text, clean):
    if re.search(r"[?？]", text):
        return False
    rest = re.sub(r"[ 。.!！…~]+", "", clean)
    closed = False
    while rest:
        ending = _WRAP_UP.match(rest)
        part = ending or _FAREWELL.match(rest) or _ADDRESS.match(rest)
        if not part:
            return False
        closed |= bool(ending)
        rest = rest[part.end():]
    return closed


# Model fallback is language-independent. Never grant a start from a quotation,
# a question about the feature, an instruction for a later time or a denial.
_QUOTED = re.compile(r"""[“”「」『』‘"«»\x60]|https?://|(?:^|\s)'[^']+'""", re.I)
_META = re.compile(
    r"^if\b|屏幕(?:录制|保护|截图)|設定画面|(?:不|别|不要|先别|不要再)看|谁说|(?:[他她它我你]|上次|之前)(?:刚才|刚刚|曾经)?说|写着|说过|记得|还记不记得|提到|翻译|转述|这段(?:话|文字|代码)|"
    r"機能|閉めて|閉じて|閉めない|閉じない|关闭|关掉|怎么还|どうやって|と言っ|って言|書いて|翻訳|ってどう|見ないで|なくていい|ないように|しないで|ならば|(?<!もし)もし(?!もし)|"
    r"\b(?:how (?:can|do|to)|said|says|told|translate|quote|remember|later|never|do not|don['’]?t|not now)\b", re.I,
)


# These are not commands to change sharing in either direction. In particular,
# stop/pause directed at the player must stay available to the media controls.
_NON_COMMAND = re.compile(
    r"(?:打开|开|开启|关闭|关|关掉|停|停掉|看(?:屏幕?|番|动画|视频)?)了(?:吗|没|没有|么|嘛|呢)$|"
    r"^(?:屏幕|屏幕共享|看屏幕?|共享屏幕)(?:已经|早就)?(?:打开|开|开启|关闭|关|关掉|停止)了$|"
    r"^(?:上回|刚才|刚刚|当时|等我|明後日|後で|今度|次回)|"
    r"(?:昨天|明天|明晚|上次|下次|待会|稍后|晚点|明日|昨日|来週|いつか|あとで|さっき)|"
    r"(?:我|你|他|她|它)(?:刚刚|刚才|早上|以前|之前|曾经|当时|已经)?说|"
    r"(?:已经|早就)(?:把)?(?:屏幕|共享|开|关|停)|(?:不想|不让|不许|不要|别|禁止)(?:让你|再|自动|帮我|给我|把)*(?:关|停|结束|断开|关闭)|"
    r"(?:还没|不是|难道|难不成|怎么还|谁说|都说|如果|要是|假如|要不要别|翻译|转述|说过|说的|说了|记得|台词|字幕里)|"
    r"(?:って(?:言|い|どう|意味|何)|と言|書いて|翻訳|セリフ|台詞|見てたら|(?<!もし)もし(?!もし)|じゃない|(?<![見み観])ないでほしい|やめないで|切らないで)|"
    r"(?:暂停|停止|继续)(?:一下)?(?:播放|音乐|视频|播放器)|(?:播放|视频|音乐)(?:暂停|停止)|一時停止|再生(?:を|は)?(?:止め|やめ|停止)|"
    r"\b(?:if|later|yesterday|tomorrow|said|says|quote|translate|pause|stop playing|don['’]?t stop|do not stop)\b", re.I,
)


# When other open/launch tools are offered, only add screen control for
# screen-related requests or pronouns referring back to a button.
_OPEN_SCREEN = re.compile(
    r"画面|看屏|一起看|屏幕|桌面|按钮|ボタン|(?:你|自己|直接|帮我)(?:来|给我)?开(?:啊|吧|呀|一下)?$|"
    r"(?:そっち|あなた|お前|自分)(?:で|が)開けて|\b(?:screen|monitor|display|button|sharing|open it)\b", re.I,
)


def semantic_watch_option(text, *, sharing, opening=False):
    """Offer one state-appropriate tool. The model must still explicitly invoke it."""
    if not isinstance(text, str) or not text.strip() or len(text) > 320 or _QUOTED.search(text):
        return None
    clean = _normalize(text)
    if not clean or _DISCUSS_SCREEN.search(clean) or _NON_COMMAND.search(clean):
        return None
    if (_wrap_up(text, clean) or _STILL_WATCHING.fullmatch(clean)
            or re.search(r"到这[里儿]?|ここまで|おしまい|終わり|(?:先|请|现在)?暂停(?:一下)?[吧啊]?$", clean)
            or watch_request(text, sharing=sharing)):
        # Direct commands already ran locally. Never offer the opposite action
        # for a sign-off while closed, or a request to look while sharing.
        return None
    if opening and not _OPEN_SCREEN.search(clean):
        return None
    if sharing:
        return "stop_watching_screen"
    if _META.search(clean) or _NOT_NOW.search(clean):
        return None
    return "start_watching_screen"


# A complaint is distinct from "are you still watching?". Require either
# a correction addressed to the assistant or an explicit screen + "still".
# ASR sometimes inserts a small っ. The optional second complaint is never
# authorization to close software.
_STILL_WATCHING = re.compile(
    r"(?:(?:(?:いや[ぁあ]?|ちょっと|おい|あれ)(?:お前|君|あなた|あんた)(?:は|が)?(?:まだ|今も)?"
    r"(?:" + _JA_VIEW + r")?|(?:まだ|今も)" + _JA_VIEW + r"|" + _JA_VIEW + r"(?:まだ|今も))"
    r"(?:見|み|観)っ?てい?る(?:ん|の)?じゃ(?:ない(?:ですか|か)?|ん)(?:よ|かよ)?"
    r"(?:[。.!? ]*(?:そして|それと|あと|それから)[ァ-ヶーa-z]{2,24}(?:も|を)?(?:もう|まだ)?"
    r"(?:閉め|閉じ|消し|止め)てい?ない(?:じゃん|よ)?)?"
    r"|(?:我)?(?:都|已经)?(?:让你|叫你|说了)(?:不用|别|不要)(?:再)?看(?:我的)?屏幕了"
    r"你?(?:怎么|为什么)还在看(?:屏幕)?)", re.I,
)
_JOIN = re.compile(
    r"[、。.!！ ]*(?:そして|それから|それと|ついでに|然后|接着|同时|顺便|并且|and then|and\b)[、。.!！ ]*"
    r"|[、。.!！]+|(?<=て)(?=画面|ポット|もう)|(?<=くれ)(?=ポット)", re.I,
)
# A recognisable second imperative can still revoke screen access when the
# other app is unknown. This grammar confers no permission to control an app.
_OTHER_CLOSE = re.compile(
    r"(?:[ァ-ヶーa-z0-9 ]{2,28}|プレイヤー)(?:を|も)?(?:閉じて|閉めて|終了して|しめて)(?:よ|ね|くれ|ください)?"
    r"|(?:关闭|关掉|退出)(?:播放器|[a-z0-9 ]{2,28})|(?:把|将)?(?:播放器|[a-z0-9 ]{2,28})(?:关掉|关闭|退出|关了)",
    re.I,
)


def _direct_stop(clean, sharing):
    return (_WATCH_STOP.fullmatch(clean) or _SCREEN_OFF.fullmatch(clean) or _JA_OFF.fullmatch(clean)
            or (sharing and _STOP_ACTIVE.fullmatch(clean)))


def _after_signoff(clean):
    # Require all words before an imperative to be known closing phrases.
    # Do not search arbitrary text for a negative verb.
    while match := _WRAP_UP.match(clean):
        clean = _normalize(clean[match.end():].lstrip(" 、。.!！"))
    return clean


def _other_close(text, sharing):
    if not re.search(r"閉め|閉じ|終了し|しめて|とじて|关|退出|close|quit|exit", text, re.I):
        return None
    clean = _normalize(text, keep_breaks=True)
    for link in _JOIN.finditer(clean):
        left, right = _normalize(clean[:link.start()]), _normalize(clean[link.end():])
        for screen, action in ((left, right), (right, left)):
            if not (_direct_stop(screen, sharing) or _direct_stop(_after_signoff(screen), sharing)
                    or (sharing and not re.search(r"[?？]", text) and _wrap_up(screen, screen))):
                continue
            action = _after_signoff(action)
            if action and _OTHER_CLOSE.fullmatch(action):
                return action
            # Includes approved alternate spellings of a named player.
            from .desktop_controls.commands import close_player_command
            if action and close_player_command(action):
                return action
    return None


def watch_companion_action(text):
    """Only return a validated normal player close when the screen stop was direct."""
    if (not isinstance(text, str) or len(text) > 160 or _QUOTED.search(text)
            or any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for c in text)):
        return None
    clean = _normalize(text)
    if _DISCUSS_SCREEN.search(clean) or _NON_COMMAND.search(clean):
        return None
    action = _other_close(text, True)
    if action:
        from .desktop_controls.commands import close_player_command
        if close_player_command(action):
            return action
    return None


def watch_request(text, *, attached=False, sharing=False, retry_stop=False):
    """Only direct requests in this owner's current utterance can change sharing."""
    if not isinstance(text, str) or not text or len(text) > 160:
        return None
    clean = _normalize(text)
    if not clean or _QUOTED.search(text) or _DISCUSS_SCREEN.search(clean):
        return None
    if (sharing and _wrap_up(text, clean)) or ((sharing or retry_stop) and _STILL_WATCHING.fullmatch(clean)):
        return "stop_watching_screen"
    if _NON_COMMAND.search(clean):
        return None
    stripped = _after_signoff(clean)
    if (_direct_stop(clean, sharing) or (stripped != clean and _direct_stop(stripped, sharing))
            or _other_close(text, sharing)):
        return "stop_watching_screen"
    if _NOT_NOW.search(clean):
        return None
    if not attached and (_INVITE.fullmatch(clean) or _JA_INVITE.fullmatch(clean)):
        return "start_watching_screen"
    if any(pattern.fullmatch(clean) for pattern in (
            _WATCH_START, _LOOK, _SCREEN_ON, _CHECK_VIEW, _CONTROL_BUTTON, _JA_ON, _JA_WATCH)):
        return "start_watching_screen"
    return None
