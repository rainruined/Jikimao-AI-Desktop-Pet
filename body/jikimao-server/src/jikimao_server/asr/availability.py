"""A failed bundled recognizer keeps text chat available without forwarding audio."""
from typing import Literal

from .asr_interface import ASRInterface


class MissingSpeechModel(FileNotFoundError):
    """Portable SenseVoice model or token file missing. Never trigger a download."""


class UnavailableASR(ASRInterface):
    def __init__(self, reason: Literal["runtime", "models"]):
        self.reason = reason

    def transcribe_np(self, audio):
        # Fail closed even if a caller bypasses the transport's microphone gate.
        raise RuntimeError("Local speech recognition unavailable")


def unavailable_fields(context):
    """Include the failure on config replies too, in case a status message was missed."""
    engine = getattr(context, "asr_engine", None)
    return {"asr_unavailable": engine.reason} if isinstance(engine, UnavailableASR) else {}
