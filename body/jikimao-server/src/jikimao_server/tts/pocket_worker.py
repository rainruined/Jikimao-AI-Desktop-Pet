"""Offline Pocket TTS worker for synthetic English presets. No network or microphone."""
import base64
from io import BytesIO
import json
from pathlib import Path
import sys
import wave

import numpy as np

if __package__:
    from .english_audio import adjust_speed
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from english_audio import adjust_speed


def load_engine(root):
    # Use a private runtime so the main application's speech recognition is unaffected.
    sys.path.insert(0, str(root / "lib"))
    import sherpa_onnx as so

    model = root / "model"
    pocket = so.OfflineTtsPocketModelConfig(
        lm_main=str(model / "lm_main.int8.onnx"), lm_flow=str(model / "lm_flow.int8.onnx"),
        encoder=str(model / "encoder.onnx"), decoder=str(model / "decoder.onnx"),
        text_conditioner=str(model / "text_conditioner.onnx"),
        vocab_json=str(model / "vocab.json"), token_scores_json=str(model / "token_scores.json"),
        voice_embedding_cache_capacity=2,
    )
    settings = so.OfflineTtsConfig(
        model=so.OfflineTtsModelConfig(pocket=pocket, num_threads=2, provider="cpu"),
        max_num_sentences=1,
    )
    if not settings.validate():
        raise ValueError("Incomplete Pocket model")
    return so.OfflineTts(settings)


def profile(root, name):
    import sherpa_onnx as so

    if name not in ("ivy", "blair"):
        raise ValueError("Invalid preset")
    with wave.open(str(root / f"{name}.wav"), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 24000):
            raise ValueError("Bad preset audio")
        samples = np.frombuffer(wav.readframes(240000), dtype="<i2")
    config = so.GenerationConfig()
    config.reference_audio = samples.astype(np.float32) / 32768
    config.reference_sample_rate = 24000
    config.silence_scale = 0.58
    config.num_steps = 4
    config.extra = {"seed": "16", "temperature": "0.65", "min_char_in_sentence": "100"}
    return config


def synthesize(engine, config, text, speed):
    if not (0.7 <= speed <= 1.4 and 0 < len(text) <= 2000):
        raise ValueError("Invalid request")
    clip = engine.generate(text, config)
    audio = np.asarray(clip.samples, dtype=np.float32)
    if audio.size < 400 or not np.isfinite(audio).all():
        raise ValueError("Invalid speech")
    # Both fixed presets leave a short voiced fragment in the first 80 ms
    # of the first decoder frame. Keep the onset of very short utterances.
    if audio.size > clip.sample_rate // 3:
        audio = audio[round(clip.sample_rate * 0.070):].copy()
        fade = round(clip.sample_rate * 0.016)
        audio[:fade] *= np.linspace(0, 1, fade)
    audio = adjust_speed(audio, speed)
    # Leave room for audio devices to wake up before the initial consonant.
    audio = np.pad(audio, (clip.sample_rate // 16, clip.sample_rate // 25))
    stream = BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, clip.sample_rate, 0, "NONE", ""))
        wav.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    return stream.getvalue()


def main():
    root = Path(sys.argv[1])
    engine = load_engine(root)
    profiles = {}
    for row in sys.stdin.buffer:
        try:
            voice, text, speed = json.loads(row)
            if voice not in profiles:
                profiles[voice] = profile(root, voice)
            data = synthesize(engine, profiles[voice], text, speed)
            response = b"WAV " + base64.b64encode(data)
        except Exception:
            response = b"ERROR"
        sys.stdout.buffer.write(response + b"\n")
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
