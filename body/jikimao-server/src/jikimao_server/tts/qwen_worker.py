"""Local Qwen3-TTS Base worker, conditioned on fixed synthetic VoiceDesign clips."""
import base64
import gc
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sys
import textwrap
import wave

# Fixed scripts for the two original, text-designed voices. The client may
# select a preset, never a path, a recording or a custom reference script.
REFERENCES = {
    "wry": (
        "Wait, you beat me by one point? Oh, I'm telling Dad! "
        "You're still awake? Come on. Move over, I'll stay with you."
    ),
    "brat": "Me? Miss you? Huh? Okay, fine. A little.",
}


def load_model(bank):
    runtime = bank.parents[1] / "voice-preview/design"
    paths = [str(bank / "lib"), str(runtime / "deps"), str(Path(__file__).resolve().parent)]
    sys.path[:0] = [p for p in paths if p not in sys.path]
    os.environ.update(
        HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false", HF_HOME=str(runtime / "hf"),
        TORCH_HOME=str(runtime / "torch"), TORCHINDUCTOR_CACHE_DIR=str(runtime / "inductor"),
        TRITON_CACHE_DIR=str(runtime / "triton"), NUMBA_CACHE_DIR=str(runtime / "numba"),
        CUDA_CACHE_PATH=str(runtime / "cuda"), MPLCONFIGDIR=str(runtime / "mpl"),
    )
    # Stay on PyTorch SDPA and avoid optional online kernel discovery.
    sys.modules["kernels"] = None
    import torch
    from faster_qwen3_tts import FasterQwen3TTS

    torch.manual_seed(9324)
    torch.set_num_threads(4)
    model = FasterQwen3TTS.from_pretrained(
        str(bank.parent / "qwen3-base"), device="cuda", max_seq_len=720,
        dtype=torch.bfloat16, attn_implementation="sdpa", local_files_only=True,
    )

    class TextLookup(torch.nn.Module):
        # Only the prompt uses this 594 MiB table. Keep its original precision
        # in system RAM and transfer only the selected rows to the GPU.
        def __init__(self, embedding):
            super().__init__()
            self.embedding = embedding.cpu()

        def forward(self, ids):
            return self.embedding(ids.cpu()).to(ids.device)

    talker = model.model.model.talker.model
    talker.text_embedding = TextLookup(talker.text_embedding)
    torch.cuda.empty_cache()
    return model


def release_memory():
    import torch
    torch.cuda.synchronize()
    gc.collect()
    torch.cuda.empty_cache()


def chunks(text, limit=200):
    # Keep short turns intact so the actor can change tone within one line.
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        for part in textwrap.wrap(sentence, width=limit, break_on_hyphens=False):
            if current and len(current) + len(part) + 1 > limit:
                yield current
                current = ""
            current = (current + " " + part).strip()
    if current:
        yield current


def synthesize(model, bank, voice, text, speed):
    if voice not in REFERENCES or not 0.7 <= speed <= 1.4 or not text.strip() or len(text) > 2000:
        raise ValueError("Invalid speech request")
    import numpy as np
    import torch
    from english_audio import adjust_speed

    segments = []
    with torch.inference_mode():
        for line in chunks(text):
            torch.manual_seed(7136)
            waves, rate = model.generate_voice_clone(
                text=line, language="English", ref_audio=bank / f"{voice}.wav",
                ref_text=REFERENCES[voice], non_streaming_mode=True,
                max_new_tokens=max(135, 2 * len(line)), temperature=0.96,
            )
            audio = np.asarray(waves[0], dtype=np.float32).reshape(-1)
            if rate != 24000 or audio.size < 400 or not np.isfinite(audio).all():
                raise ValueError("Invalid speech")
            segments.append(np.pad(audio, (840, 840)))
    samples = adjust_speed(np.concatenate(segments), speed)
    stream = BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return stream.getvalue()


def render_requests(model, bank, rows, responses):
    warm = False
    for row in rows:
        if row == b"UNLOAD\n":
            # No response frame. Keep imports and the CUDA context for a faster
            # restart. Only this inference thread ever accesses the model.
            model, warm = None, False
            release_memory()
            continue
        try:
            voice, text, speed = json.loads(row)
            if model is None:
                model = load_model(bank)
            # CUDA graph capture consumes random numbers on the first call.
            # Use the same priming turn whether preview or live speech comes first.
            if not warm and text != "Fine.":
                synthesize(model, bank, voice, "Fine.", 1.0)
            data = synthesize(model, bank, voice, text, speed)
            warm = True
            response = b"WAV " + base64.b64encode(data)
        except Exception:
            response = b"ERROR"
        responses.write(response + b"\n")
        responses.flush()


def main():
    # Third-party progress bars and prints must never enter the response pipe.
    with os.fdopen(os.dup(1), "wb") as responses:
        os.dup2(2, 1)
        bank = Path(sys.argv[1])
        render_requests(None, bank, sys.stdin.buffer, responses)


if __name__ == "__main__":
    main()
