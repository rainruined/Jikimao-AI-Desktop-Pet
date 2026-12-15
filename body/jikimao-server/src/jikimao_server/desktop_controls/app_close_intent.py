"""Parse one named, normal application close without consulting desktop state."""
import re
import unicodedata

from .browser_intent import _EN_ORDINALS, _KO_ORDINALS, browser_intent, japanese_close_subject, spoken_initials
from .commands import _NUM, _number
from .launch_intent import _ZH_LEAD, _ZH_SUFFIX, close_name


# Do not turn an unrecognised modifier, a second target or a second action
# into part of a fuzzy application name.
_UNSAFE = re.compile(
    r"[。;；!！?？]|不|勿|没说|先别|禁止|所[有剩]|全部|每个|其他|其它|另一个|多个|"
    r"同时|一起|还有|强行|强制|强退|杀掉|结束任务|结束进程|进程|命令|指令|设置为|自动|"
    r"吗$|呢$|怎么|如何|什么|为什么|是否|是不是|没关|关了没|关闭了|关掉了|之类的|例如|提及|说把|"
    r"\b(?:all|both|every|other|another|next|last|previous|any|and|or|then|force\w*|forcibly|kill|terminate|"
    r"process(?:es)?|not|never|how|what|when|why|if|please\s+do)\b|"
    r"強制|すべて|しないで|閉じない|ないで|ません|と言|って言|もし|どうして|なぜ|"
    r"그리고|강제|모두|전부|말고|하지마|닫지마", re.I,
)
_UNRESOLVED = re.compile(
    r"[,，、]|后台|前台|窗口|窗体|关闭|关掉|关一下|关了|退出|第|[0-9一二两三四五六七八九十百几]+个|"
    r"(?<=.)[和与及跟或と과와](?=.)|再开|并且|随后|再把|再帮|接下来|发消息|发送|再给|"
    r"浏览器|标签页?|选项卡|网页|页面|命名|提到|我说|说出|告诉|示例|例子|用法|意思|"
    r"\b(?:window(?:s)?|background|close|exit|quit|current|active|this|that|the|tab|browser|"
    r"(?:[0-9]+(?:st|nd|rd|th)|" + "|".join(_EN_ORDINALS) + r"))\b|"
    r"ブラウザ|ウ[ィイ]ンド[ウー]|番目|つ目|バックグラウンド|閉じ|閉め|終了|"
    r"ない|なくて|って|でした|です|なら|ので|けど|なぜ|やめ|そして|から|開い|開け|して|次に|"
    r"開く|起動|お願い|言っ|意味|ください|させ|なさい|ぬ$|[かねよ]$|を|送信|削除|"
    r"^(?:じゃ[あー]?|では|そしたら|さっき|先ほど|それ|あれ|これ|もう$|ちょっと$)|"
    r"브라우저|번째|백그라운드|종료|닫아|창$|이것|그것|모든", re.I,
)
_ZH_BACKGROUND = re.compile(r"^(?:正在|在)?(?:后台|最小化)(?:里面?)?(?:正在)?(?:运行着?|打开|挂着)?的?\s*")
_ZH_ORDER = rf"(?:第\s*{_NUM}(?:\s*[个号])?|{_NUM}\s*号)"
_EN_ORDER = rf"(?:{'|'.join(_EN_ORDINALS)}|[0-9]{{1,4}}(?:st|nd|rd|th))"


def _english(label):
    label = re.sub(r"^background\s+|\s+(?:running\s+)?in the background$", "", label, flags=re.I)
    if match := re.fullmatch(rf"({_EN_ORDER})\s+(?:window of (.+)|(.+) window)", label, re.I):
        word = match[1].casefold()
        number = _EN_ORDINALS.index(word) + 1 if word in _EN_ORDINALS else int(word[:-2])
        return match[2] or match[3], number
    if match := re.fullmatch(r"(.+)\s+window\s+(?:number\s+|#)?([0-9]{1,4})", label, re.I):
        return match[1], int(match[2])
    return re.sub(r"\s+window$", "", label, flags=re.I), None


def _window(label):
    """Normalise the window noun so both ordinal positions share one range check."""
    label = _ZH_BACKGROUND.sub("", label)
    if not label.endswith("窗口"):
        return label, None
    label = label[:-2].strip()
    if re.fullmatch(_ZH_ORDER, label):
        return "", None
    if match := re.fullmatch(rf"(.+?)的?\s*({_ZH_ORDER})", label):
        return match[1], _number(re.search(_NUM, match[2])[0])
    if match := re.fullmatch(rf"({_ZH_ORDER})\s*(.+)", label):
        return match[2].removesuffix("的"), _number(re.search(_NUM, match[1])[0])
    return label.removesuffix("的"), None


def _target(line):
    if en := re.fullmatch(r"(?:close|quit|exit),?\s+(?:(?:the|my)\s+)?(.+?)(?:,?\s+please)?[.]?", line, re.I):
        return _english(en[1])
    line = re.sub(r"关一下(?=吧?$)", "关掉", line)
    line = _ZH_SUFFIX.sub("", _ZH_LEAD.sub("", line)).strip()
    if zh := re.fullmatch(
            r"(?:关闭|关掉|关一下|退出|关上)(?:一下|下)?\s*[,、]?\s*(?:(?:那个|这个)\s*[,、]?\s*)?(.+?)|"
            r"(?:把|将)?\s*(.+?)\s*[,、]?\s*(?:给我|帮我)?(?:关掉|关闭|退出|关了|关上|关一下)", line):
        return _window(zh[1] or zh[2])

    # ASR inserts spaces around particles. Keep spaces inside Latin app names.
    compact = re.sub(r"(?<![a-z0-9]) +| +(?![a-z0-9])", "", line, flags=re.I)
    ja, inverted = japanese_close_subject(compact)
    if ja:
        label = re.sub(r"^(?:この|その|あの)[、,]?", "", ja, count=1)
        # An inverted verb can also begin a report or a question. Do not turn
        # a sentence fragment into a speculative application name.
        if inverted and re.search(r"^[ぁ-ん]|[ぁ-ん]$", label):
            return "", None
        label = re.sub(r"(?:の)?(?:アプリ|ソフト|クライアント)$", "", label)
        label = re.sub(r"^バックグラウンド(?:の|で(?:動いている|実行中の))", "", label)
        label = re.sub(rf"(?:の)?第?({_NUM})(?:番目|つ目)の?", r"第\1个", label)
        return _window(re.sub(r"(?:の)?ウ[ィイ]ンド[ウー]$", "窗口", label))
    if ko := re.fullmatch(r"(.+?)[을를]?(?:닫아|종료해)(?:줘|주세요)?[.]?", compact):
        label = re.sub(r"^백그라운드(?:의|에서(?:실행중인|열려있는))?", "", ko[1])
        for n, word in enumerate(_KO_ORDINALS, 1):
            label = label.replace(word + "번째", f"第{n}个")
        label = re.sub(r"([0-9]{1,4})번째", r"第\1个", label)
        return _window(re.sub(r"창$", "窗口", label))
    return "", None


def close_target(line):
    """Return an untrusted label for the launcher's existing close_name validation."""
    line = unicodedata.normalize("NFKC", line)
    if not line or len(line) > 180 or _UNSAFE.search(line):
        return "", None
    name, index = _target(line)
    name = spoken_initials(name.strip())
    if not name or _UNRESOLVED.search(name) or (index is not None and not 1 <= index <= 100):
        return "", None
    label = close_name("关闭" + name)
    if not label or re.fullmatch(
            r"[a-z0-9ァ-ヴ]|キュー?|(?:チャット)?ジー?(?:[ピビ]ー?|ティー?)?|g[pb]|チャット", label, re.I):
        return "", None
    # Also catch "exit Chrome" and translated quit verbs even if the browser
    # grammar reserves a different verb. A tab must never become an app close.
    if browser_intent(line) or browser_intent("关闭" + name):
        return "", None
    return name, index
