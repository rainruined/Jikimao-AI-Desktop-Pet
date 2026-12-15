"""Private pipe worker for the optional GPT-SoVITS Interactive runtime.

Run only with the local speech Python environment. No server imports or sockets.
"""
import base64
import io
import json
import os
from pathlib import Path
import re
import sys


def initialize(home):
    global np, sf, torch, Inference, device, config, root
    root = home
    config = json.loads((root / "engine.local.json").read_bytes())
    sys.path[:0] = [str((root / config["engine"]).resolve())] + [
        str((root / p).resolve()) for p in config.get("libraries", [])]
    import numpy as np
    import soundfile as sf
    import torch
    try:
        import jieba_fast
    except ImportError:
        import jieba
        import jieba.posseg
        sys.modules["jieba_fast"] = jieba
        sys.modules["jieba_fast.posseg"] = jieba.posseg
    from run_inference import GPTSoVITSInference as Inference
    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        budget = 1900 * 1024**2 / torch.cuda.get_device_properties(0).total_memory
        torch.cuda.set_per_process_memory_fraction(min(1., budget), 0)
    torch.set_num_threads(5)
    torch.set_grad_enabled(False)


class Japanese:
    def __init__(self, info):
        self.engine = Inference(gpt_path=str(root / info["gpt"]), sovits_path=str(root / info["sovits"]),
                                prompt_cache_path=str(root / info["prompt"]), device=device, cpu_threads=4)
        self.rate = self.engine.sample_rate

    def speak(self, text, speed):
        return np.concatenate(list(self.engine.synthesize_stream(
            text, text_lang="all_ja", speed=speed, chunk_length=20, pause_length=.16)))


class _Params:
    """Data-only compatibility for legacy HParams saved in the v2ProPlus checkpoint."""


def _mapping(obj):
    if isinstance(obj, _Params):
        obj = vars(obj)
    return {k: _mapping(v) for k, v in obj.items()} if isinstance(obj, dict) else obj


class Chinese:
    def __init__(self, info, *, prepare=False):
        from run_inference import DictToAttrRecursive, load_gpt, load_sovits_new, resolve_backend
        from GPT_SoVITS.module.models import SynthesizerTrn

        dtype = torch.float16 if device == "cuda" else torch.float32
        self.frontend = Inference.__new__(Inference)
        self.frontend.gpt_device = device
        self.frontend.gpt_is_half = device == "cuda"
        self.gpt = load_gpt(str(root / info["gpt"]), resolve_backend(device))
        with torch.serialization.safe_globals([(_Params, "utils.HParams")]):
            state = load_sovits_new(str(root / info["sovits"]))
        hps = DictToAttrRecursive(_mapping(state["config"]))
        hps.model.semantic_frame_rate = "25hz"
        hps.model.version = "v2ProPlus"
        self.rate = hps.data.sampling_rate
        model = SynthesizerTrn(hps.data.filter_length // 2 + 1,
                               hps.train.segment_size // hps.data.hop_length,
                               n_speakers=hps.data.n_speakers, **hps.model)
        if hasattr(model, "enc_q"):
            del model.enc_q
        model.load_state_dict(state["weight"], strict=True)
        self.model = model.to(device, dtype=dtype).eval()
        if prepare:
            self.audio_config = hps.data
            return
        with np.load(root / info["prompt"], allow_pickle=False) as ref:
            self.ph = ref["ph"].tolist()
            self.codes = torch.from_numpy(ref["codes"]).to(device)
            self.bert, self.spec, self.sv = (
                torch.from_numpy(ref[key]).to(device, dtype=dtype) for key in ("b", "spec", "sv")
            )

    def _sentence(self, line, speed):
        phones, bert, _ = self.frontend.get_phones_and_bert(line, "zh", "v2", "zh")
        if not phones:
            return None
        features = torch.cat([self.bert, bert], dim=1).unsqueeze(0)
        ids = torch.tensor([self.ph + phones], dtype=torch.long, device=device)
        pred, _ = self.gpt.model.infer_panel(
            ids, torch.tensor([ids.shape[-1]], device=device), self.codes, features,
            top_k=10, top_p=1., temperature=.94, early_stop_num=350)
        generated = pred[:, self.codes.shape[-1]:].unsqueeze(0)
        pcm = self.model.decode(generated, torch.tensor([phones], device=device), self.spec,
                                noise_scale=.35, speed=speed, sv_emb=self.sv)
        return pcm[0, 0].float().cpu().numpy()

    def speak(self, text, speed):
        parts = []
        for line in re.findall(r"[^。！？!?\n]+[。！？!?]*", text):
            while line.strip():
                end = len(line)
                if end > 28:
                    breaks = [m.end() for m in re.finditer(r"[，、,；： ]", line[:28])]
                    end = breaks[-1] if breaks and breaks[-1] >= 8 else 26
                phrase, line = line[:end].strip(), line[end:]
                if not re.search(r"\w", phrase):
                    continue
                pcm = self._sentence(phrase, speed)
                if pcm is not None:
                    if parts:
                        parts.append(np.zeros(int(self.rate * .12), dtype=np.float32))
                    parts.append(pcm)
        return np.concatenate(parts)


def serve(output):
    engines = {}
    for req in sys.stdin.buffer:
        try:
            voice, text, speed = json.loads(req)
            if voice not in engines:
                cls = {"tyc": Japanese, "fushun": Chinese}[voice]
                engines[voice] = cls(config["voices"][voice])
            engine = engines[voice]
            wave = engine.speak(text, speed)
            if not wave.size or not np.isfinite(wave).all() or np.max(abs(wave)) < .001:
                raise ValueError("Empty PCM")
            wav = io.BytesIO()
            sf.write(wav, wave / max(1., np.max(abs(wave)) * 1.05), engine.rate, format="WAV", subtype="PCM_16")
            output.write(b"WAV " + base64.b64encode(wav.getvalue()) + b"\n")
        except Exception as exc:
            output.write(b"ERR " + type(exc).__name__.encode("ascii", "replace") + b"\n")
        output.flush()


if __name__ == "__main__":
    # Keep third-party startup messages out of the binary protocol.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as output:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        initialize(Path(sys.argv[1]))
        serve(output)
