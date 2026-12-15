"""The current conversation owns its voice snapshot and speculative speech jobs."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
import re
from uuid import uuid4

from loguru import logger

from .conversation_language import current_language

JKM_PREFETCH = "jkm-tts-prefetch"
_EMPTY = re.compile(r"""[\s.,!?，。！？'"』」）】]+""")
_current = ContextVar("speech_turn", default=None)


def audible(text):
    return bool(text and _EMPTY.sub("", text))


def spoken_pair(language, ja, zh):
    """Use the same language mapping in chat, short actions, touch and its WAV cache."""
    if language in ("en", "ko"):
        return ""
    if language == "zh":
        return zh
    if language == "multi":
        return ja or zh
    if language in ("auto", "both") and (ja or zh):
        # Preserve explicit placement instead of guessing from kanji or proper names.
        return ja + "\n" + (zh if not ja or language == "both" else "")
    return ja


def compatible_line(voice_language, line, conversation_language):
    """A single-language reply can only use the selected, compatible voice."""
    if "\n" in line:
        # Never interpret part of a single-language reply as a second, online row.
        return ""
    if voice_language in (conversation_language, "multi"):
        return line
    if voice_language in ("auto", "both"):
        # Give the hybrid engine an explicit boundary even for all-kanji Japanese.
        if conversation_language == "ja":
            return spoken_pair(voice_language, line, "")
        if conversation_language == "zh":
            return spoken_pair(voice_language, "", line)
    return ""


def spoken_line(text):
    turn = _current.get()
    language = turn.conversation_language if turn else current_language()
    if language != "default":
        return compatible_line(turn.language if turn else language, text.strip(), language)
    ja, _, zh = text.partition("\n")
    return spoken_pair(turn.language if turn else "ja", ja.strip(), zh.strip())


def first_expression(actions):
    expressions = getattr(actions, "expressions", None)
    return expressions[0] if expressions else None


def select_engine(engine, expression, text, quiet):
    """Keep old engines untouched. ActiveVoice owns its immutable per-turn variants."""
    select = getattr(type(engine), "select_engine", None)
    return select(engine, expression, text=text, quiet=quiet) if select else engine


def start(text, expression=None):
    """Called from the bilingual stream before its translation arrives."""
    turn = _current.get()
    if turn and turn.language in ("ja", "multi", "auto") and turn.prefetch and audible(text):
        turn.start(spoken_pair(turn.language, text, ""), expression)


def _discard(job, engine):
    try:
        path = job.result()
        if path:
            engine.remove_file(path)
    except asyncio.CancelledError:
        pass
    except Exception as exc:
        logger.debug("Discarded speech job ({})", type(exc).__name__)


class SpeechTurn:
    def __init__(self, engine, *, prefetch=True, quiet=False):
        self.quiet = quiet
        snapshot = getattr(type(engine), "snapshot", None)
        self.engine = snapshot(engine) if snapshot else engine
        self.language = getattr(self.engine, "language", "ja")
        self.conversation_language = current_language()
        self.prefetch = prefetch and engine is not None and self.conversation_language == "default"
        self.slots = asyncio.Semaphore(2)
        self.pending = []
        self.closed = False

    @contextmanager
    def bind(self):
        token = _current.set(self)
        try:
            yield self
        finally:
            _current.reset(token)
            self.clear()

    async def _generate(self, text, engine):
        async with self.slots:
            if not self.closed:
                return await engine.async_generate_audio(
                    text=text, file_name_no_ext="speech-" + uuid4().hex
                )

    def start(self, text, expression=None):
        # Bound speculative work even if a malformed reply never supplies captions.
        if not self.closed and len(self.pending) < 4:
            engine = select_engine(self.engine, expression, text, self.quiet)
            self.pending.append(((text, engine), asyncio.create_task(self._generate(text, engine))))

    async def synthesize(self, text, expression=None):
        engine = select_engine(self.engine, expression, text, self.quiet)
        job = None
        for i, ((line, voice), candidate) in enumerate(self.pending):
            if line == text and voice is engine:
                job = self.pending.pop(i)[1]
                break
        if job is None:
            job = asyncio.create_task(self._generate(text, engine))
        try:
            # Cancelling to_thread does not stop a native synthesizer writing a file.
            return await asyncio.shield(job)
        except asyncio.CancelledError:
            job.add_done_callback(lambda task: _discard(task, self.engine))
            raise

    def clear(self):
        self.closed = True
        for _, job in self.pending:
            job.add_done_callback(lambda task: _discard(task, self.engine))
        self.pending.clear()
