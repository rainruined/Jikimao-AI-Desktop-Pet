"""Isolated offline inference over the existing PCM pipe."""
import base64
import io
import json
import os
from pathlib import Path
import re
import sys
import wave

import numpy as np

SAMPLE_RATE = 24000
_SEGMENT = 256


def _phones(voice, text):
    if voice.startswith("jf_"):
        from bundled_ja import phonemes
    elif voice.startswith("af_"):
        from bundled_en import phonemes
    elif voice.startswith("zf_"):
        from bundled_zh import phonemes
    else:
        raise ValueError("Unsupported voice")
    return phonemes(text).strip()


def _segments(phonemes):
    """Split long responses at a pause. Keep the duration predictor in range."""
    while len(phonemes) > _SEGMENT:
        end = max(phonemes.rfind(mark, _SEGMENT // 2, _SEGMENT) for mark in ".?!,;:…")
        if end < 0:
            end = phonemes.rfind(" ", 1, _SEGMENT)
        end = end + 1 if end > 0 else _SEGMENT
        yield phonemes[:end].strip()
        phonemes = phonemes[end:].lstrip()
    if phonemes:
        yield phonemes


class Synthesizer:
    def __init__(self, bank):
        # The private CPython runtime uses ._pth and -I, so neither the working
        # directory nor the caller's PYTHONPATH participates in imports.
        sys.path[:0] = [str(bank / "runtime"), str(Path(__file__).resolve().parent)]
        self.bank = bank
        self.session = None
        self.styles = {}

    def _load_kokoro(self):
        import onnxruntime as ort

        self.vocab = json.loads((self.bank / "tokenizer.json").read_bytes())["model"]["vocab"]
        cfg = ort.SessionOptions()
        cfg.intra_op_num_threads = min(4, os.cpu_count() or 1)
        cfg.inter_op_num_threads = 1
        cfg.log_severity_level = 3
        cfg.enable_mem_pattern = False
        cfg.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(str(self.bank / "onnx/model_quantized.onnx"),
                                           sess_options=cfg, providers=["CPUExecutionProvider"])

    def render(self, voice, text, speed):
        if not isinstance(text, str) or not 0 < len(text) <= 2000 or not 0.7 <= speed <= 1.4:
            raise ValueError("Invalid speech request")
        if voice == "vv_bii_58":
            from bundled_bii import render
            return render(self.bank, text, speed)
        if voice == "qwen_brat":
            from bundled_brat import render
            return render(self.bank, text, speed)
        if not re.fullmatch(r"[ajz]f_[a-z]{2,20}", voice):
            raise ValueError("Invalid voice")
        if self.session is None:
            self._load_kokoro()
        if voice not in self.styles:
            self.styles[voice] = np.fromfile(self.bank / "voices" / (voice + ".bin"), dtype="<f4").reshape(510, 1, 256)
        phones = _phones(voice, text)
        if not phones.strip(" ,.!?;:…—"):
            raise ValueError("Nothing to pronounce")
        chunks = []
        length = 0
        for phrase in _segments(phones):
            ids = [self.vocab[c] for c in phrase if c in self.vocab]
            if not ids:
                continue
            inputs = {"input_ids": np.asarray([[0, *ids, 0]], dtype=np.int64),
                      "style": self.styles[voice][len(ids)],
                      "speed": np.asarray([speed], dtype=np.float32)}
            audio = self.session.run(["waveform"], inputs)[0].reshape(-1)
            length += audio.size
            if length > SAMPLE_RATE * 360:
                raise ValueError("Utterance too long")
            chunks.append(audio)
        samples = np.concatenate(chunks)
        peak = np.max(np.abs(samples))
        if not np.isfinite(peak) or peak < .005:
            raise ValueError("Invalid audio")
        # Avoid clipping while keeping quiet intonation within a sentence.
        pcm = np.rint(samples * (24576 / peak)).astype("<i2")
        stream = io.BytesIO()
        with wave.open(stream, "wb") as wav:
            wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", ""))
            wav.writeframes(pcm.tobytes())
        return stream.getvalue()


def main():
    worker = Synthesizer(Path(sys.argv[1]).resolve(strict=True))
    for row in sys.stdin.buffer:
        try:
            clip = worker.render(*json.loads(row))
            response = b"WAV " + base64.b64encode(clip)
        except Exception:
            response = b"ERROR"
        sys.stdout.buffer.write(response + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
