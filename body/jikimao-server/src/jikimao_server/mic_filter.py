"""Local microphone checks before ASR, interruption or attaching audio to an API request."""
import asyncio
import json
import re

import numpy as np

from . import jikimao_desktop_audio as desktop, jikimao_voiceprint as voice
from .output_guard import playback_quiet

SR = voice.SR
_FRAME = int(0.08 * SR)
_TAIL = 8 * SR


async def music_in_background():
    """Read local output activity only. Never start desktop capture to filter lyrics."""
    from .desktop_controls.music import playback_active
    try:
        return await asyncio.wait_for(asyncio.to_thread(playback_active), .5)
    except (OSError, asyncio.TimeoutError):
        return False


def local_recognizer(engine):
    # Unknown or remote engines must not receive unverified singing to decide
    # whether a user called us. The portable build ships Sherpa.
    return type(engine).__module__.rsplit(".", 1)[-1] in {
        "sherpa_onnx_asr", "faster_whisper_asr", "whisper_cpp_asr", "fun_asr",
    }


_CALLED = re.compile(
    r"^(?:<\|[^|<>]{1,24}\|>\s*)*(?:(?:喂|嘿|那个|你好|hey|hi|ねえ|저기)[,，、!！\s]*)?"
    r"(?:[极極吉集及机][其奇器][猫貓]|じきまお|とてもねこ|ジェミニ(?:ちゃん)?|"
    r"지키마오|제미니(?:짱)?|(?:gemini(?:[- ]?(?:chan|ちゃん|酱))?|jikimao)(?![a-z]))"
    r"[\s,，、!！。.:：]*", re.I,
)


def addressed_during_music(text):
    """Without a voiceprint, accept a direct call or an explicit player command."""
    from .desktop_controls.commands import media_command
    if called := _CALLED.match(text.strip()):
        return text.strip()[called.end():].strip()
    return text if media_command(text) else ""


def _audio(x):
    # De-emphasize low-frequency hum, and normalize each short frame for
    # alignment so one loud effect cannot dominate an otherwise different clip.
    x = np.asarray(x, dtype=np.float32).reshape(-1)
    x = x[-(len(x) // _FRAME * _FRAME):]
    diff = x.copy()
    diff[1:] -= 0.85 * x[:-1]
    frames = diff.reshape(-1, _FRAME)
    energy = np.sqrt(np.mean(frames * frames, axis=1))
    floor = max(1e-5, float(energy.max()) * 0.16)
    frames /= np.maximum(energy[:, None], floor)
    return diff


def matches_playback(mic, reference, *, cautious=False):
    """Find a shared waveform despite VAD padding, volume changes and speaker delay.

    Use a bounded FFT to find the best alignment. Require agreement across
    active frames, not just the presence of a common sound or a similar voice.
    """
    if reference is None or min(len(mic), len(reference)) < 3 * _FRAME:
        return False
    samples = _audio(mic[-_TAIL:])
    played = _audio(reference[-(_TAIL + 4 * SR):])
    n = 1 << (len(played) + len(samples) - 2).bit_length()
    corr = np.fft.irfft(np.fft.rfft(played, n) * np.fft.rfft(samples[::-1], n), n)
    lag = int(np.argmax(np.abs(corr))) - len(samples) + 1
    # The end of this recording should be close to the newest playback block.
    # The microphone may contain silence at either end from VAD.
    if not -SR <= len(played) - len(samples) - lag <= 3 * SR:
        return False
    aligned = np.zeros_like(samples)
    start, stop = max(0, -lag), min(len(samples), len(played) - lag)
    if stop - start < 3 * _FRAME:
        return False
    aligned[start:stop] = played[start + lag:stop + lag]
    x = samples.reshape(-1, _FRAME)
    y = aligned.reshape(-1, _FRAME)
    xx = np.sum(x * x, axis=1)
    yy = np.sum(y * y, axis=1)
    active = xx >= 0.5 * _FRAME
    if active.sum() < 3:
        return False
    sim = np.abs(np.sum(x * y, axis=1)) / np.sqrt(np.maximum(xx * yy, 1e-6))
    similarity = sim[active]
    if np.mean(similarity >= 0.36) >= 0.72 and np.median(similarity) >= 0.52:
        return True
    # Room reflections and automatic gain control weaken the direct sound.
    # With no enrolled speaker, also reject a weaker match at the same lag
    # throughout the phrase. A single shared effect still cannot veto speech.
    return bool(cautious and np.mean(similarity >= 0.25) >= 0.75 and np.median(similarity) >= 0.38)


def _watch_check(audio, unregistered):
    """Use one snapshot for alignment and coverage. Never start a loopback session."""
    needed = min(len(audio), _TAIL)
    ref = desktop.recent_playback(needed / SR + 3.5)
    if ref is not None and np.isfinite(ref).all():
        if matches_playback(audio, ref, cautious=unregistered):
            return "playback"
        if len(ref) >= max(needed, 3 * _FRAME) and np.any(np.abs(ref[-needed:]) >= desktop.SILENCE_RMS):
            return None
    # A missing, incomplete or silent reference cannot rule out output on
    # another device. Preserve the usual enrolled-speaker policy in this case.
    return "stop_only" if unregistered else None


async def unregistered_without_reference():
    """An unregistered user can still speak when output is confirmed quiet."""
    try:
        if await asyncio.wait_for(asyncio.to_thread(playback_quiet), .45):
            return voice.VoiceCheck("off")
    except (OSError, asyncio.TimeoutError):
        pass
    return voice.VoiceCheck("stop_only")


async def classify(audio, *, watching, strict=False, margin=0, probe=False):
    result = await voice.check(audio, strict=watching or strict)
    # This connection may make matching stricter without rewriting the enrollment
    # or lowering the required score. Ignore malformed or out-of-range values.
    if (result.decision in ("owner", "stranger") and result.threshold is not None
            and type(margin) in (int, float) and 0 < margin <= 0.10):
        threshold = min(1.0, result.threshold + margin)
        decision = "owner" if result.score is not None and result.score >= threshold else "stranger"
        result = voice.VoiceCheck(decision, result.score, threshold, result.pet_score)
    if result.decision in ("stranger", "self", "unverified", "enrolling"):
        return result
    if watching:
        blocked = await asyncio.to_thread(_watch_check, audio, result.decision == "off")
        if blocked == "stop_only" and not probe:
            # A short interruption probe always needs a live reference.
            return await unregistered_without_reference()
        if blocked:
            return voice.VoiceCheck(blocked, result.score, result.threshold)
    return result


async def confirm_barge_in(samples, *, watching, margin=0):
    """A short, ephemeral speaker check. Never run ASR or start a turn here."""
    if not isinstance(samples, list) or not 9 * 512 <= len(samples) <= 36 * 512:
        return False
    try:
        audio = np.asarray(samples, dtype=np.float32)
    except (ValueError, TypeError, OverflowError):
        return False
    if audio.ndim != 1 or not np.isfinite(audio).all() or not np.any(audio):
        return False
    result = await classify(audio, watching=watching, strict=True, margin=margin, probe=True)
    return result.decision == "owner" or (watching and result.decision == "off")


async def report(send, result):
    """Window-local diagnostics only, without frames, transcript or identity vector."""
    def rounded(value):
        return round(float(value), 3) if value is not None and np.isfinite(value) else None

    await send(json.dumps({
        "type": "jikimao-mic-status",
        "decision": "playback" if result.decision == "stop_only" else result.decision,
        "score": rounded(result.score), "threshold": rounded(result.threshold),
    }))
