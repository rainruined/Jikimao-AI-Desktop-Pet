"""Identify disposable feeds from explicit format cues, never a host or duration."""
import re
import unicodedata


def _plain(text):
    return unicodedata.normalize("NFKC", text or "").strip()


_FORMAT = re.compile(
    r"短視頻|短视频|短影音|随机切片|(?:滚动|刷|视频|推荐)信息流|刷视频|竖屏快刷|短视频流|"
    r"(?:精彩|搞笑|影视|高能|名场面|名場面)(?:混剪|剪辑|切片|集锦)|"
    r"(?:主播|直播|视频|动画|番剧|动漫|综艺|电影|游戏)切片|"
    r"(?:^|[\s【\[#|/·_-])(?:切片|混剪|精彩剪辑|信息流|推荐流|ショート動画|切り抜き)(?:$|[\s】\]#|/·_-])|"
    r"(?:#|/|\b(?:youtube|yt)\s+)shorts?\b|(?:#|/|\binstagram\s+)reels?\b|"
    r"(?:^|[\s【\[#|/·_-])(?:shorts|reels)(?:$|[\s】\]#|/·_-])|"
    r"\b(?:short[\s-]*video(?:s| feed)?|scrolling feed|random clips?)\b|"
    r"ショート動画|切り抜き動画", re.I,
)
_FEED_OBSERVATION = re.compile(
    r"^(?:\[\d\d:\d\d\]\s*)?(?:画面(?:中|是|为|显示|正在播放)?|当前(?:正在播放)?|正在(?:看|刷|播放))?"
    r"(?:一(?:个|段|条|则))?(?:竖屏|搞笑|随机|普通)?(?:短[视視][频頻]|短影音|视频切片|随机切片|切片视频|"
    r"信息流|推荐流|ショート動画|切り抜き動画|short video|youtube shorts)|"
    r"(?:向上滑动|快速滑动|连续上滑|滑到下一条).{0,12}(?:视频|画面|内容)", re.I,
)
_OWNER_VIEWING = re.compile(
    r"(?:现在|这[个条段]|刚刚?|正在|开始|一起|先|换成|在|我|随便)(?:正?在)?(?:看|刷|滑|划|放)?"
    r"(?:了|到|个|条|的是|的是个|的是一条|一下|几[个条段])?(?:短视[频頻]|短影音|(?:随机|主播|视频)?切片|信息流)|"
    r"(?:^|现在|先|一起|陪我|正在|我在)刷(?:会儿?|几条|一下)?(?:短)?视频|"
    r"(?:this|watching|scrolling)\s+(?:a\s+)?(?:short video|shorts|reels|random clip)|"
    r"(?:今|この|さっきの)(?:ショート動画|切り抜き)", re.I,
)
_KEEP = re.compile(
    r"记住|记一下|记下来|记下这|记在.{0,5}(?:心里|日记|回忆)|帮我记|收藏|存下来|保留这|留作纪念|别忘(?:了|记)?这|"
    r"(?:这[条个段幕次]|刚才|这一刻|对我).{0,16}(?:很重要|太重要|很有意义|特别有意义|珍贵|珍惜|难忘|特别喜欢|最喜欢|很感动|意义非凡|意义重大|特别感动)|"
    r"(?:特别喜欢|最喜欢|很珍惜|永远忘不了|很感动|超喜欢|真的很喜欢).{0,10}(?:这[条段个幕次]|刚才)|"
    r"覚えて(?:て|おいて|ほしい)|記録して|大切な思い出|忘れないで|"
    r"\b(?:please remember|remember this|save this|means a lot to me|special to me)\b", re.I,
)
_NEGATIVE = re.compile(
    r"(?:别|不要|不用|不必|无需|不想|不需要|不许|不要再|没必要).{0,8}(?:记|留|存|收藏)|忘掉|别存|不要保存|"
    r"没记住|没记下|记住了吗|记住了没|是否记住|记不住|不值得记|不重要|别收藏|"
    r"(?:字幕|旁白|角色|他|她)(?:说|写|喊|让).{0,8}(?:记住|记下|收藏)|"
    r"覚えないで|忘れて|(?:don't|do not|never|no need to)\s+(?:remember|save|keep)", re.I,
)
_SCENE = re.compile(
    r"这[条个段幕帧人猫只位部首些俩]|那[条个段幕人猫只位]|刚才|刚刚|上一条|下一条|镜头|屏幕|视频|切片|"
    r"字幕|画面|好笑|有趣|搞笑|哈哈|笑死|什么梗|你看|看看|好可爱|好萌|评[价论]|"
    r"^(?:他|她|它|这[也就是真的可太]|那[也就是真的可太]|哇|卧槽|草|噗|嘿|啊|笑|哦|嗯|太|怎么|好家伙)|"
    r"これ|あれ|この|その|さっき|面白い|かわいい|\b(?:this|that|clip|video|lol|funny)\b", re.I,
)


def source(window):
    return bool(_FORMAT.search(_plain(window)))


def observation(text):
    return bool(_FEED_OBSERVATION.search(_plain(text)))


def viewing(text):
    line = _plain(text)
    if re.search(r"剧里|番里|片中|主角|角色|他在|她在|他正|她正|[她他]说|别刷|不刷|不看|别看|之前|昨天", line):
        return False
    return bool(_OWNER_VIEWING.search(line))


def treasured(text):
    line = _plain(text)
    return bool(_KEEP.search(line) and not _NEGATIVE.search(line))


def keep_scene(text):
    """Do not turn a separate fact (e.g. 'remember my birthday') into a clip save."""
    line = _plain(text)
    return treasured(line) and bool(
        re.search(r"这[条段幕帧]|这一[刻幕段]|刚才|画面|视频|片段|切片|场景|镜头|この|さっき|this", line, re.I)
        or re.fullmatch(r"(?:请|帮我|麻烦你|请你)?(?:记住|记下来|记一下|收藏|覚えておいて)(?:吧|哦|啦)?[。！!？?]*", line)
    )


def related(text):
    return bool(_SCENE.search(_plain(text)) or viewing(text))
