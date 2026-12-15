"""Timing and short-lived deduplication for shared viewing. Never starts screen capture."""
from collections import deque
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from random import random
import re

from . import initiative


_INTERMISSION = re.compile(
    r"^\s*(?:画面中?|视频|屏幕上?|播放器|当前|此时|正在|依然|一直|仍在|只[有是]|"
    r"播放|显示|出现了?|是|进入|处于|停在|的|了|[，,：:\s])*"
    r"(?:片头(?:曲|动画)?|片尾(?:曲|字幕)?|暂停(?:中|菜单|画面|状态)?|黑屏|空白画面|"
    r"广告(?:时间)?|加载中|缓冲中|演职员表|OP|ED)"
    r"(?=[，,。.！!\s（(：:、…]|$|正|仍|尚|还|已|画面|字幕|滚动|播放|响起|出现|开始|"
    r"继续|显示|停留|持续|覆盖|结束|没有|中的|界面|菜单|动画|切换|快要|时间)",
    re.I,
)


def topic(summary):
    if not isinstance(summary, str) or _INTERMISSION.search(summary):
        return ""
    return re.sub(r"[\W_]+", "", summary.casefold())[:160]


def similar(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    return min(len(a), len(b)) >= 8 and SequenceMatcher(None, a, b, autojunk=False).ratio() >= .87


@dataclass
class Turn:
    token: str
    version: int
    stamp: float
    scene: str
    source: float


@dataclass
class Playback:
    """Explicit transport state wins. Motion is only a fallback for unsupported players."""
    paused: bool = False
    candidate: bool = False
    version: int = 0
    check_after: float = 0.
    changed: int = 0
    changed_at: float = 0.

    def frame(self, changed, now):
        if not self.paused:
            return
        if not changed:
            self.changed = 0
        elif now - self.changed_at >= 4:
            # One change can just be the pause overlay appearing or disappearing.
            self.changed += 1
            self.changed_at = now

    def transition(self, paused, now):
        self.version += 1
        self.changed = 0
        self.changed_at = now
        self.check_after = now + 8
        if self.paused == paused:
            return False
        self.paused = paused
        return True


@dataclass
class Cadence:
    # Sample once per delivered turn. Sampling on every tick favours the earliest time.
    jitter: float = field(default_factory=random)
    recent: deque = field(default_factory=lambda: deque(maxlen=3))
    failed_until: float = 0.
    issued: float = 0.
    arrived: float = 0.
    active: Turn | None = None

    def eligible(self, notes, now, idle, score, *, frame_at=0., motion_at=0.):
        if self.active or self.failed_until > now or not notes:
            return False
        seen, _, summary = notes[-1]
        age = now - seen
        if seen <= self.issued or not 0 <= age <= 55:
            return False
        # The normal note lifetime is 40 s. A slow retry may use the next
        # few seconds only with new motion and a recent frame to recheck.
        if age > 40 and not (0 <= now - self.arrived <= 10 and self.arrived >= seen
                             and 0 <= now - frame_at <= 15 and motion_at > seen):
            return False
        if not initiative.watch_due(idle, score, jitter=self.jitter):
            return False
        key = topic(summary)
        return bool(key) and not any(similar(key, prev) for prev, _ in self.recent)

    def finish(self, uid, turn, text, now):
        if turn is not self.active:
            return
        self.active = None
        if isinstance(text, str) and text.strip():
            self.issued = turn.source
            self.recent.append((turn.scene, " ".join(text.split())[:120]))
            self.jitter = random()
            initiative.delivered(uid, turn.stamp)
        else:
            # A busy renderer, blank response or exhausted budget is not speech.
            # Do not spin on the same failure while waiting for a fresh observation.
            self.failed_until = now + 20
            initiative.release(uid, turn.stamp)
