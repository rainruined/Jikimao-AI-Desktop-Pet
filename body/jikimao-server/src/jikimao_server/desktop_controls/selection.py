"""A local, one-turn selection. Never trust a path from a chat/tool argument."""
from dataclasses import dataclass, field
import re
from time import monotonic
import unicodedata

from .name_match import compact

_SELECT = re.compile(
    r"(?:帮我|就|请|那|我)?(?:选|选择|打开|要|我要|是|就要)?第?([123一二三两壹贰叁])(?:个|项|个吧|个就好|号|个那个|番目|つ目|番)?"
    r"(?:吧|啊|就行|那个|打开|を開いて|にして|でお願い|で|をお願い)?"
    r"|(?:open|choose|select)?(?:the)?(first|second|third)(?:one)?"
)
_INDEX = {group: i for i, terms in enumerate((("一","1","壹","first"), ("二","2","两","贰","second"), ("三","3","叁","third"))) for group in terms}


@dataclass(frozen=True)
class Selection:
    number: int
    matches: tuple = field(repr=False)
    expires: float = field(default_factory=lambda: monotonic()+90)

    def current(self, number):
        return self.number+1 == number and monotonic() <= self.expires

    def select(self, text):
        reply = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).casefold().strip("。！？、,.!?")
        if len(self.matches) == 1 and reply in {"是", "对", "就是这个", "打开", "好", "嗯", "是的", "うん", "はい", "それ", "お願い", "yes"}:
            return self.matches[0]
        if match := _SELECT.fullmatch(reply):
            index = _INDEX[match[1] or match[2]]
            return self.matches[index] if index < len(self.matches) else None
        drive = re.fullmatch(r"(?:(?:选|打开|就|要|是){0,2})([a-z])(?:盘|ドライブ)(?:的|那个|的那个|の方|のほう|吧)?",reply)
        if drive:
            matches = [m for m in self.matches if m[0].anchor[0].casefold()==drive[1]]
        elif re.fullmatch(r"(?:选|要|就|是|打开)?(?:带|有|含)?[\w-]{2,36}(?:的|那个|的那个)", reply):
            name = compact(re.sub(r"^(?:选|要|就|是|打开)?(?:带|有|含)?|(?:的那个|那个|的)$", "", reply))
            if len(name) < 2 or re.search(r"否|不|没|别|取消", name):
                return None
            matches = [m for m in self.matches if name in compact(m[0].name)]
        else:
            return None
        return matches[0] if len(matches) == 1 else None

    def labels(self):
        """Only for the local subtitle, not speech, history, or tool content."""
        labels = []
        for i, (path, *_) in enumerate(self.matches, 1):
            title = path.name
            if sum(m[0].name == title for m in self.matches) > 1 and path.parent.name:
                title = path.parent.name + " / " + title
            title = re.sub(r"[^\w .()（）·-]", "", title)
            if len(title) > 25:
                title = title[:12] + "…" + title[-10:]
            labels.append(f"{i} · {path.drive[0]}盘 {title}")
        return "　".join(labels)
