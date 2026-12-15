"""Prepare the Chinese preset once using a trusted, local GPT-SoVITS environment."""
import argparse
import io
import json
import os
from pathlib import Path
import sys
import zipfile


def main():
    project = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("JIKIMAO_SOVITS_HOME")
                                                         or project / ".runtime/voices/selected"))
    parser.add_argument("--voices", type=Path, required=True, help="neiroha-all-characters.zip")
    parser.add_argument("--hubert", type=Path, required=True, help="Directory containing Chinese HuBERT")
    parser.add_argument("--sv", type=Path, required=True, help="Local ERes2NetV2 speaker weights")
    args = parser.parse_args()
    home = args.home.resolve()
    cfg = json.loads((home / "engine.local.json").read_bytes())
    voice = cfg["voices"]["fushun"]
    dest = (home / voice["prompt"]).resolve()
    if dest.exists() or dest.suffix != ".npz" or not dest.is_relative_to(home):
        parser.error("Choose a new .npz prompt path inside the local voice directory")
    archive = args.voices.resolve()
    hubert_dir = str(args.hubert.resolve())
    os.environ.update(SV_MODEL_PATH=str(args.sv.resolve()), TORCH_FORCE_WEIGHTS_ONLY_LOAD="1",
                      TRANSFORMERS_OFFLINE="1", HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      TOKENIZERS_PARALLELISM="false", TORCHDYNAMO_DISABLE="1")
    sys.path.insert(0, str(project / "body/jikimao-server/src/jikimao_server/tts"))
    import sovits_worker as worker

    os.chdir(home / cfg["engine"])
    worker.initialize(home)
    import numpy as np
    import soundfile as sf
    import torch
    import tomllib
    from scipy.signal import resample_poly
    from transformers import HubertModel
    from GPT_SoVITS.module.mel_processing import spectrogram_torch
    from GPT_SoVITS.sv import SV

    with zipfile.ZipFile(archive) as pack:
        meta = tomllib.loads(pack.read("runtime/voices/al-ship-50102-zh-194/voice.toml").decode("utf8"))
        sample, rate = sf.read(io.BytesIO(pack.read(meta["reference_audio"])), dtype="float32")
    if sample.ndim > 1:
        sample = sample.mean(axis=1)
    engine = worker.Chinese(voice, prepare=True)
    device = worker.device
    dtype = torch.float16 if device == "cuda" else torch.float32
    x = torch.from_numpy(resample_poly(sample, 16000, rate)).unsqueeze(0)
    sv = SV("cpu", False).compute_embedding3(x)
    hubert = HubertModel.from_pretrained(hubert_dir, local_files_only=True).cpu().eval()
    ssl = hubert(torch.nn.functional.pad(x, (0, 9600))).last_hidden_state.transpose(1, 2)
    codes = engine.model.extract_latent(ssl.to(device, dtype=dtype))[0, 0].unsqueeze(0)
    data = engine.audio_config
    waveform = torch.from_numpy(resample_poly(sample, engine.rate, rate)).unsqueeze(0)
    spec = spectrogram_torch(waveform, data.filter_length, engine.rate, data.hop_length, data.win_length, center=False)
    ph, bert, _ = engine.frontend.get_phones_and_bert(meta["prompt_text"], "zh", "v2", "zh")
    arrays = dict(ph=np.asarray(ph, dtype=np.int64), b=bert.cpu().numpy(), codes=codes.cpu().numpy(),
                  spec=spec.cpu().numpy(), sv=sv.cpu().numpy())
    if not all(x.size and np.isfinite(x).all() for x in arrays.values()):
        raise ValueError("Invalid conditioning features")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("xb") as out:
        np.savez(out, **arrays)
    print("Prepared", dest.name)


if __name__ == "__main__":
    main()
