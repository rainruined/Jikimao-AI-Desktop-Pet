"""Persistent offline English synthesizer. Run via kokoro_en, never as a server."""
import base64
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import tempfile
import wave

import numpy as np
import sherpa_onnx as so


def load_engine(bank, accent):
    model = bank / "model.onnx"
    if not model.is_file():
        model = bank / "model.int8.onnx"
    # v1.1 requires all 103 slots, starting with af_maple, af_sol and bf_vale.
    # Change only slot zero of a private copy, keeping the shared bank intact.
    styles = np.fromfile(bank / "voices.bin", dtype="<f4").reshape(103, 510, 256)
    styles[0] = 0.67 * styles[2] + 0.33 * styles[1]
    with tempfile.TemporaryDirectory(prefix="jikimao-en-") as directory:
        voices = Path(directory) / "voices.bin"
        styles.tofile(voices)
        config = so.OfflineTtsConfig(
            model=so.OfflineTtsModelConfig(
                kokoro=so.OfflineTtsKokoroModelConfig(
                    model=str(model), voices=str(voices), tokens=str(bank / "tokens.txt"),
                    data_dir=str(bank / "espeak-ng-data"), dict_dir=str(bank / "dict"),
                    lexicon=str(bank / f"lexicon-{accent}-en.txt"),
                ),
                provider="cpu", num_threads=min(os.cpu_count() or 1, 5),
            ),
            max_num_sentences=1,
        )
        if not config.validate():
            raise ValueError("Invalid local model")
        return so.OfflineTts(config)


def synthesize(engine, voice, text, speed):
    sid = {"midnight": 0, "sol": 1, "vale": 2}[voice]
    pitch = 1.18 if voice == "midnight" else 1.0
    # Compensate duration before lifting Midnight's pitch. Leave Vale and Sol unchanged.
    pace = speed * (1.045 / pitch if voice == "midnight" else 1.0)
    clip = engine.generate(text, sid=sid, speed=pace)
    samples = np.asarray(clip.samples, dtype=np.float32)
    if not samples.size:
        raise ValueError("Empty audio")
    if pitch != 1.0:
        samples = np.interp(np.arange(0, samples.size, pitch), np.arange(samples.size), samples)
    stream = BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, clip.sample_rate, 0, "NONE", ""))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return stream.getvalue()


def main():
    bank = Path(sys.argv[1])
    engine = accent = None
    for row in sys.stdin.buffer:
        try:
            voice, text, speed = json.loads(row)
            if not (0.7 <= speed <= 1.4 and 0 < len(text) <= 2000):
                raise ValueError("Invalid request")
            requested = "us" if voice == "sol" else "gb"
            if requested != accent:
                engine = accent = None
                engine = load_engine(bank, requested)
                accent = requested
            raw = synthesize(engine, voice, text, speed)
            result = b"WAV " + base64.b64encode(raw)
        except Exception:
            result = b"ERROR"
        sys.stdout.buffer.write(result + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
