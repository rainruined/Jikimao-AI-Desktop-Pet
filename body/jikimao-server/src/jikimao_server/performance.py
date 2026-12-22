"""Short-lived per-role measurements. No prompts, URLs, tool arguments or credentials."""
from collections import defaultdict, deque
from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
import re
from statistics import median
from threading import Lock
import time

from .memory_scope import bound_role

WINDOW = 32
_valid_tasks = frozenset(("chat", "quick", "vision", "watch", "anime_summary", "summary",
                          "review_search", "peek", "transcribe", "tap", "image", "launch"))
_guard = Lock()
_samples = defaultdict(lambda: deque(maxlen=WINDOW))
_audio = defaultdict(lambda: deque(maxlen=WINDOW))
_turn = ContextVar("jikimao_timing", default=None)


def measurement_role():
    """Honor the task's character first. Unbound UI reads follow the active one."""
    from .backend_api import active_role_id
    return bound_role() or active_role_id()


@dataclass
class _Turn:
    started: float
    kind: str
    role: str
    active: bool = True


@contextmanager
def conversation(*, audio_input=False, enabled=True):
    value = None
    if enabled:
        value = _Turn(time.perf_counter(), "voice" if audio_input else "chat", measurement_role())
    token = _turn.set(value)
    try:
        yield
    finally:
        if value:
            with _guard:
                value.active = False
        _turn.reset(token)


def note_route(task):
    value = _turn.get()
    if value and task in ("chat", "vision", "quick"):
        with _guard:
            if value.active and value.kind != "voice":
                value.kind = task


def audio_sent():
    """First non-empty audio payload sent for this turn, including tool filler speech."""
    value = _turn.get()
    if value:
        with _guard:
            if value.active:
                value.active = False
                elapsed = round((time.perf_counter() - value.started) * 1000)
                _audio[value.role, value.kind].append(max(0, elapsed))


def _count(source, key):
    n = source.get(key) if isinstance(source, dict) else getattr(source, key, None)
    return n if type(n) is int and 0 <= n < 1_000_000_000 else None


@dataclass(frozen=True)
class Sample:
    model: str
    effort: str
    first: int | None
    total: int
    success: bool
    retries: int
    prompt_tokens: int | None
    total_tokens: int | None


class Measurement:
    """One model request, including server fallback attempts before the first delta."""

    def __init__(self, task):
        self.task = task
        self._role = measurement_role()
        self._started = None
        self._first = None
        self._attempts = 0
        self._done = False
        self._prompt = self._total = None

    def attempt(self, model, effort=""):
        if self._started is None:
            self._started = time.perf_counter()
        self._attempts += 1
        public_name = isinstance(model, str) and re.fullmatch(
            r"gemini-helium|(?:gemini-|grok-)[0-9]+(?:\.[0-9]+)?(?:-[a-z0-9]{1,14}){0,5}(?:\((?:low|medium|high)\))?",
            model, re.I)
        self._model = model if public_name else "自定义模型"
        # An explicit non-reasoning request is distinct from provider defaults.
        self._effort = effort if effort in ("none", "minimal", "low", "medium", "high") else ""

    def usage(self, source):
        # Streaming updates are cumulative. Never sum repeated deltas, store
        # unknown fields, or infer costs from provider-specific token counts.
        for field, attr in (("prompt_tokens", "_prompt"), ("promptTokenCount", "_prompt"),
                            ("total_tokens", "_total"), ("totalTokenCount", "_total")):
            n = _count(source, field)
            if n is not None:
                setattr(self, attr, n)

    def _elapsed(self):
        return max(0, round((time.perf_counter() - self._started) * 1000))

    def first(self):
        if self._first is None and self._started is not None:
            self._first = self._elapsed()

    def finish(self, success):
        if self._done or self._started is None or self.task not in _valid_tasks:
            return
        item = Sample(self._model, self._effort, self._first, self._elapsed(),
                      bool(success), max(0, self._attempts - 1), self._prompt, self._total)
        with _guard:
            if not self._done:
                self._done = True
                _samples[self._role, self.task].append(item)


def snapshot():
    role = measurement_role()
    with _guard:
        copied = [(task, list(items)) for (uid, task), items in _samples.items() if uid == role and items]
        audio = [dict(task=name, calls=len(items), first_audio_ms=round(median(items)))
                 for (uid, name), items in _audio.items() if uid == role and items]
    rows = []
    for name, items in copied:
        # A recent API/model switch must not relabel older samples as new-model latency.
        current = items[-1]
        items = [x for x in items if x.model == current.model and x.effort == current.effort]
        good = [x for x in items if x.success]
        first = [x.first for x in good if x.first is not None]
        prompt = [x.prompt_tokens for x in good if x.prompt_tokens is not None]
        totals = [x.total_tokens for x in good if x.total_tokens is not None]
        rows.append(dict(task=name, calls=len(items), successes=len(good),
                         model=items[-1].model, effort=items[-1].effort,
                         retries=sum(x.retries for x in items),
                         reported=len(totals),
                         prompt_tokens=round(median(prompt)) if prompt else None,
                         total_tokens=round(median(totals)) if totals else None,
                         first_ms=round(median(first)) if first else None,
                         total_ms=round(median(x.total for x in good)) if good else None))
    return {"rows": rows, "window": WINDOW, "audio": audio}
