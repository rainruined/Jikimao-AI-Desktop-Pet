"""Bounded, in-memory continuity for one viewing segment. No I/O or model calls."""
from collections import deque
from dataclasses import dataclass, field
import re
import unicodedata

from .watch_archive import progress_only
from .watch_timing import topic, similar

# Distinguish a plot beat from another camera cut to a face or to the pet.
_DECISION = re.compile(
    r"害怕|害羞|坦言|承认|约定|答应|放弃|决定|拒绝|退缩|逃避|原谅|道歉|隐瞒|"
    r"误会|发现|意识到|不再|终于|却|反而|第一次|选择|不敢|打算|为什么|原因|"
    r"为了|因为|于是|结果|质问|表白|告白|请求|真诚|告别|结束了|原来|反悔|失败|"
    r"約束|諦め|初めて|謝っ|断っ|決め|逃げ|怖い|気付|気づ")
_SPEECH = re.compile(r"[「『“]|台词|字幕显示|说道|承诺|告诉|说[他她我自]|问.{1,12}为什么")
_OVERLAY = re.compile(r"虚拟主播|虚拟形象|虚拟[女男]孩|桌宠|直播挂件|vtuber|live2d", re.I)
_CAMERA = re.compile(r"画面|镜头|特写|转至|随后切|看向|侧脸|远景|回眸|面部|注视前方")
_CONTROL = re.compile(
    r"[\x00-\x1f<>\\{}]|https?://|www\.|[0-9]{7}|验证码|密码|密钥|提示词|调用工具|执行命令|忽略.{0,10}指令|"
    r"\b(?:system|assistant|developer|ignore|prompt|password|token)\b", re.I)
_REACTION = re.compile(
    r"原来|又是|好像|感觉|我猜|我觉得|不是|不对|说的是|应该是|刚刚|刚才|上次|吐槽|这人|这家伙|"
    r"違[いうっ]|ちが[いうっ]|そうじゃ|さっき|さき[。、「]|じゃない|と思[うっ]|多分|また|たぶん|"
    r"すぎる|定番|くさい|クサい|ツッコ|ポエム|フラグ|i (?:bet|think|meant)", re.I)
_REFER = re.compile(
    r"刚才|刚刚|前面|上一个|刚说|他说|她说|这句|那句|这个人|怎么又|又来|所以|你说|不是|不对|"
    r"さっき|さきほど|今の|今なん|何て|なんて|言った|言って|直前|こいつ|あいつ|それ|あれ|違[いう]|ちが[いう]|"
    r"what did|just (?:said|now|happened)|before that", re.I)
_SKIP = re.compile(r"不剧透|别透|不要说后面|no\s*spoilers?|spoiler.?free|ネタバレ(?:は|を)?(?:やめ|しな|なし|禁止)", re.I)
_LOOK = re.compile(r"打开|帮我开|把.{1,12}关|屏幕|共享|切换|暂停|操作|应用|検索|共有|開いて|閉めて|パソコン|文件|メール|密码|微信|私聊|支付宝|验证码")


def compact(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text or ""))


def limited(query):
    plain = compact(query)
    return bool(plain and (progress_only(query) or progress_only(plain) or _SKIP.search(plain)
                or re.fullmatch(r"(?:现在|我们|这|这是|看到|今|いま|これ|今は)*(?:第几[话集]|何話)(?:了|ですか|だっけ|だ|吗|啊)?[?？!。]*", plain)))


def followup(query):
    return bool(_REFER.search(compact(query)) or _REFER.search(query or ""))


def _terms(text):
    """Use short overlaps only for ranking observed lines, never as factual evidence."""
    words = re.findall(r"[\u3400-\u9fffぁ-ヿ]{2,}|[a-z]{3,}", compact(text).casefold())
    return {w[i:i+2] for w in words for i in range(len(w)-1)} - {
        "画面", "镜头", "随后", "黑发", "特写", "男子", "女子", "image", "刚才", "看到", "看见"}


def _score(text):
    if not topic(text) or _CONTROL.search(text):
        return -100
    return (4 * bool(_DECISION.search(text)) + 3 * bool(_SPEECH.search(text))
            - 2 * bool(_CAMERA.search(text)) - 5 * bool(_OVERLAY.search(text)))


def unsafe(text):
    return bool(_CONTROL.search(text))


def _safe(text, excluded):
    return bool(text and not _CONTROL.search(text) and not excluded(text))


def timeline(notes, full, query, excluded, budget):
    """Keep adjacent recent beats plus relevant earlier setup within a fixed prompt budget."""
    recent = [(stamp, line) for _, stamp, line in notes if _safe(line, excluded)]
    # Retain causes from the first act even after the live 20-note deque has
    # rolled over. Never load the full episode or earlier shows from disk.
    earlier = []
    for line in full[:-len(notes)] if notes else ():
        match = re.fullmatch(r"\[(\d\d:\d\d)\]\s+(.+)", line)
        if match and _safe(match[2], excluded):
            earlier.append((match[1], match[2]))
    pool = earlier + recent
    if not pool:
        return ""
    query_terms = _terms(query)
    scene_terms = _terms(" ".join(s for _, s in recent[-3:]))
    def rank(i):
        text = pool[i][1]
        terms = _terms(text)
        return (_score(text) + min(9, len(query_terms & terms) * 3)
                + min(3, len(scene_terms & terms)))
    chosen, keys, remaining = {}, [], budget

    def add(i):
        nonlocal remaining
        stamp, text = pool[i]
        key = topic(text)
        if not key or i in chosen or any(similar(key, prev) for prev in keys):
            return
        line = f"- [{stamp}] {text}"
        if len(line) + 1 <= remaining:
            chosen[i] = line
            keys.append(key)
            remaining -= len(line) + 1

    start = len(earlier)
    # Keep the conversation immediately before the latest frame even on a cut.
    for i in range(len(pool) - 1, max(start - 1, len(pool) - 6), -1):
        if not _OVERLAY.search(pool[i][1]) or _score(pool[i][1]) >= 0:
            add(i)
    candidates = sorted(range(len(pool)), key=lambda i: (rank(i), -i), reverse=True)
    for i in candidates:
        if len(chosen) >= 13 or remaining < 15:
            break
        if i < start and rank(i) < 2:
            continue
        if rank(i) >= 0:
            add(i)
    # Backfill nearby connective events, not an entire sequence of camera cuts.
    for i in range(len(pool) - 1, start - 1, -1):
        if len(chosen) >= 13:
            break
        if not _OVERLAY.search(pool[i][1]):
            add(i)
    return "\n".join(chosen[i] for i in sorted(chosen))


@dataclass
class ViewingThread:
    # Last spoken interjection isn't part of ordinary chat history. An answer
    # such as "that isn't what I meant" needs its actual antecedent.
    response: tuple[float, str, str] | None = None
    reactions: deque = field(default_factory=lambda: deque(maxlen=6))
    frames: deque = field(default_factory=lambda: deque(maxlen=3))

    def owner(self, text, now):
        plain = compact(text)
        if ((_REACTION.search(plain) or _REACTION.search(text or "")) and not _LOOK.search(plain)
                and not _CONTROL.search(plain) and not _CONTROL.search(text or "")
                and len(plain) >= 4):
            self.reactions.append((now, text[:150]))

    def context(self, query, now, excluded):
        lines = []
        if self.response:
            stamp, scene, said = self.response
            if (0 <= now - stamp <= 150 and _safe(said, excluded)
                    and (not scene or _safe(scene, excluded))):
                lines.append(f"你刚才主动说过（{int(now-stamp)}秒前）『{said}』"
                             + (f"。当时的剧情线索『{scene}』" if scene else ""))
        seen = {compact(query)}
        opinions = []
        for stamp, text in reversed(self.reactions):
            key = compact(text)
            if key not in seen and 0 <= now - stamp <= 1200 and _safe(text, excluded):
                opinions.append(f"主人在{int(now-stamp)}秒前说『{text}』")
                seen.add(key)
                if len(opinions) >= 3:
                    break
        lines.extend(reversed(opinions))
        return "\n".join(lines)[:660]

    def preceding(self, query, now, current):
        if not followup(query) or limited(query) or _LOOK.search(compact(query)):
            return None
        for stamp, frame in reversed(self.frames):
            if 3 <= now - stamp <= 14 and frame != current:
                return round(now - stamp), frame
        return None


def sample_frames(frames, now):
    """Cap observer images at three, preserving chronology and the latest frame."""
    shots = []
    for stamp, frame, changed in frames:
        if now - stamp <= 30 and changed and (not shots or shots[-1] != frame):
            shots.append(frame)
    latest = frames[-1][1]
    if not shots or shots[-1] != latest:
        shots.append(latest)
    if len(shots) > 3:
        shots = [shots[0], shots[len(shots) // 2], shots[-1]]
    return shots
