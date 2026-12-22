"""Offline Grok-chan voice. Only the portable Windows worker starts llama-tts."""
from contextlib import contextmanager
import ctypes
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from uuid import uuid4
import wave


_MODEL = "Qwen3-TTS-12Hz-0.6B-Base.Q8_0.gguf"
_PROJECTOR = "mmproj-Qwen3-TTS-12Hz-0.6B-Base-Q8_0.gguf"
_REFERENCE = "814cf02187e869b6b4b42ed376f2aa50232a0b4594dc85bc58d0ec71b0f8dd69"
_TRANSCRIPT = "Me? Miss you? Huh? Okay, fine. A little."
_REQUIRED = ("ggml.dll", "ggml-base.dll", "ggml-cpu-x64.dll", "libomp.dll", "llama-common.dll",
             "llama.dll", "mtmd.dll", "audiotsm/wsola.py", "audiotsm/io/array.py")
_RATE = 24000
_CACHE = {}
_GUARD = threading.Lock()


def installed(bank: Path) -> bool:
    """Check for the pinned synthetic preset and the projector with the reference encoder."""
    folder = bank / "brat"
    try:
        return (
            (folder / _MODEL).stat().st_size == 646211264
            and (folder / _PROJECTOR).stat().st_size == 587081344
            and (folder / "llama-tts.exe").stat().st_size == 49664
            and (folder / "brat.wav").stat().st_size == 260684
            and sha256((folder / "brat.wav").read_bytes()).hexdigest() == _REFERENCE
            and all((folder / name).is_file() for name in _REQUIRED)
        )
    except OSError:
        return False


@contextmanager
def _pipe():
    # llama-tts accepts filenames. Two single-client Windows pipes keep both
    # the utterance and synthesized audio off disk and out of the command line.
    import _winapi as win

    name = "\\\\.\\pipe\\jikimao-" + uuid4().hex
    flags = win.PIPE_ACCESS_DUPLEX | win.FILE_FLAG_OVERLAPPED | win.FILE_FLAG_FIRST_PIPE_INSTANCE
    reject_remote_clients = 0x08
    handle = win.CreateNamedPipe(name, flags, reject_remote_clients, 1, 8192, 8192, 0, win.NULL)
    try:
        yield name, handle
    finally:
        win.CloseHandle(handle)


def _wait(proc, op, deadline):
    import _winapi as win

    millis = max(0, int(1000 * (deadline - time.monotonic())))
    status = win.WaitForMultipleObjects([op.event, int(proc._handle)], False, millis)
    if status != win.WAIT_OBJECT_0:
        op.cancel()
        op.GetOverlappedResult(True)
        if status == win.WAIT_TIMEOUT:
            raise TimeoutError("Speech generation timed out")
        raise OSError("Speech engine exited before finishing")
    count, error = op.GetOverlappedResult(True)
    if error:
        raise OSError("Incomplete speech pipe operation")
    return count


def _connect(proc, handle, deadline):
    import _winapi as win

    _wait(proc, win.ConnectNamedPipe(handle, overlapped=True), deadline)
    peer = ctypes.c_ulong()
    check = ctypes.windll.kernel32.GetNamedPipeClientProcessId
    if not check(ctypes.c_void_p(handle), ctypes.byref(peer)) or peer.value != proc.pid:
        raise OSError("Unexpected speech pipe client")


def _exchange(proc, writer, reader, phrase, deadline):
    import _winapi as win

    # The Windows CLI reads -f in text mode. A DOS EOF terminates the input
    # without waiting for the caller to close the handle before the last read.
    payload = phrase.encode("utf-8") + b"\x1a"
    _connect(proc, writer, deadline)
    op, _ = win.WriteFile(writer, payload, overlapped=True)
    if _wait(proc, op, deadline) != len(payload):
        raise OSError("Incomplete speech input")
    _connect(proc, reader, deadline)
    raw = bytearray()
    expected = 44
    while len(raw) < expected:
        op, _ = win.ReadFile(reader, 65536, overlapped=True)
        if not _wait(proc, op, deadline):
            raise OSError("Incomplete speech output")
        raw.extend(op.getbuffer())
        if len(raw) >= 44:
            expected = 8 + int.from_bytes(raw[4:8], "little")
            if not 44 < expected <= _RATE * 2 * 32 + 44:
                raise ValueError("Invalid speech output length")
    if len(raw) != expected or proc.wait(timeout=max(0, deadline - time.monotonic())):
        raise OSError("Speech generation failed")
    with wave.open(BytesIO(raw), "rb") as audio:
        if audio.getparams()[:3] != (1, 2, _RATE) or audio.getnframes() < 400:
            raise ValueError("Invalid speech audio")
        pcm = audio.readframes(audio.getnframes())
        if len(pcm) != audio.getnframes() * 2 or not pcm.strip(b"\x00"):
            raise ValueError("Incomplete or silent speech audio")
        return pcm


def _synthesize(folder, phrase, deadline):
    # Pass fixed filenames relative to our own working directory. The narrow
    # Windows CLI cannot reliably decode non-ASCII absolute install paths.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    # A clean Windows installation can use the VC runtime shipped with CPython.
    env["PATH"] = os.pathsep.join((str(Path(env["SYSTEMROOT"]) / "System32"),
                                  str(Path(sys.executable).resolve().parent)))
    env["HF_HUB_OFFLINE"] = "1"
    threads = max(1, min(10, (os.cpu_count() or 4) - 1))
    frames = min(360, max(85, 2 * len(phrase) + 30))
    with _pipe() as (source, writer), _pipe() as (target, reader):
        args = [
            str(folder / "llama-tts.exe"), "--offline", "--log-disable", "--device", "none",
            "--no-mmproj-offload", "-m", _MODEL, "-mm", _PROJECTOR, "--tts-lang", "en",
            "--tts-speaker-file", "brat.wav", "--tts-speaker-text", _TRANSCRIPT,
            "--seed", "7136", "--temp", "0.96", "--top-k", "50", "--top-p", "1.0",
            "--threads", str(threads), "--fit", "off", "-c", "768", "-b", "128", "-ub", "128",
            "-n", str(frames), "--no-escape", "-f", source, "-o", target,
        ]
        with subprocess.Popen(args, cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as proc:
            try:
                return _exchange(proc, writer, reader, phrase, deadline)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


def _segments(text):
    text = " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", text).split())
    while text:
        end = min(180, len(text))
        if end < len(text):
            pause = max(text.rfind(sign, 80, end) for sign in ".!?,;:")
            if pause < 0:
                pause = text.rfind(" ", 60, end)
            if pause >= 0:
                end = pause + 1
        phrase, text = text[:end].strip(), text[end:].lstrip()
        if re.search(r"[a-zA-Z0-9]", phrase):
            yield phrase


def _expire(key, expires):
    with _GUARD:
        if key in _CACHE and _CACHE[key][0] == expires:
            del _CACHE[key]


def _pcm(folder, phrase, deadline):
    # This worker is serialized. Keep a few very short repeats for quick
    # replay and rate changes. Keys contain a digest, never the original text.
    now = time.monotonic()
    key = (folder, sha256(phrase.encode("utf-8")).digest())
    with _GUARD:
        if key in _CACHE and _CACHE[key][0] > now:
            return _CACHE[key][1]
    if now >= deadline:
        raise TimeoutError("Speech generation timed out")
    samples = _synthesize(folder, phrase, deadline)
    if len(samples) <= 8 * _RATE * 2:
        expires = time.monotonic() + 30
        with _GUARD:
            if len(_CACHE) >= 4:
                del _CACHE[next(iter(_CACHE))]
            _CACHE[key] = (expires, samples)
        timer = threading.Timer(30, _expire, (key, expires))
        timer.daemon = True
        timer.start()
    return samples


def render(bank: Path, text: str, speed: float) -> bytes:
    """Return mono 24 kHz PCM WAV. No character-provided files or runtime flags."""
    if not isinstance(text, str) or not 0 < len(text) <= 2000 or not 0.7 <= speed <= 1.4:
        raise ValueError("Invalid speech request")
    if not installed(bank):
        raise FileNotFoundError("Incomplete Grok-chan voice bank")
    folder = (bank / "brat").resolve()
    deadline = time.monotonic() + 80
    pcm = b"".join(_pcm(folder, phrase, deadline) for phrase in _segments(text))
    if not pcm:
        raise ValueError("Nothing to pronounce")
    if speed != 1.0:
        import numpy as np

        if __package__:
            from .english_audio import adjust_speed
        else:
            from english_audio import adjust_speed
        sys.path.insert(0, str(folder))
        try:
            samples = adjust_speed(np.frombuffer(pcm, "<i2").astype(np.float32) / 32768, speed)
        finally:
            sys.path.pop(0)
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()
    out = BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setparams((1, 2, _RATE, 0, "NONE", ""))
        dst.writeframes(pcm)
    return out.getvalue()
