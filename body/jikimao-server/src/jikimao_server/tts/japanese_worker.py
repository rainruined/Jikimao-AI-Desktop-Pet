"""CPU-only speech worker for the optional Japanese pack. Protocol is stdin/stdout, never TCP."""
import base64
from io import BytesIO
import json
import logging
import os
from pathlib import Path
import shutil
import sys
from types import SimpleNamespace


def _offline(event, args):
    if event in ("socket.connect", "socket.getaddrinfo"):
        raise OSError("Offline speech worker")


def _link_or_copy(src, dst):
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)


class _SelectedModel:
    """Read-only AivisSpeech model lookup, scoped to one hash-verified female speaker."""
    current = None

    def select(self, voice, folder):
        import aivmlib
        from japanese_bank import pack_file, verify

        path = pack_file(folder, f"models/{voice.model}.aivmx")
        verify(path, voice.sha256)
        with path.open("rb") as f:
            manifest = aivmlib.read_aivmx_metadata(f).manifest
        if str(manifest.uuid) != voice.model:
            raise ValueError("Model ID mismatch")
        speaker = next(s for s in manifest.speakers if str(s.uuid) == voice.speaker_uuid)
        style = next(s for s in speaker.styles if s.local_id == voice.local_id)
        self.info = SimpleNamespace(manifest=manifest, file_path=path)
        self.selected = manifest, speaker, style
        self.current = voice

    def get_aivm_info(self, uuid):
        if self.current.model != str(uuid):
            raise ValueError("Unknown model")
        return self.info

    def get_aivm_manifest_from_style_id(self, style_id):
        if self.current.speaker != int(style_id):
            raise ValueError("Unknown style")
        return self.selected

    def update_model_load_state(self, uuid, is_loaded):
        # The engine owns its in-memory model. There is no shared installation to update.
        pass


class _Aivis:
    def __init__(self, engine, temp):
        # Isolate engine cache repair and logs from a running AivisSpeech installation.
        sys.path.insert(0, str(engine))
        from voicevox_engine.utility import path_utility
        path_utility.get_save_dir = lambda: temp
        from voicevox_engine.tts_pipeline.style_bert_vits2_tts_engine import StyleBertVITS2TTSEngine

        cache = temp / "BertModelCaches"
        source = engine.parent / "data/BertModelCaches"
        for name in ("models--tsukumijima--deberta-v2-large-japanese-char-wwm-onnx",
                     "models--tsukumijima--tsqyomi-models"):
            if (source / name).is_dir():
                shutil.copytree(source / name, cache / name, copy_function=_link_or_copy)
        self.catalog = _SelectedModel()
        self.engine = StyleBertVITS2TTSEngine(self.catalog, use_gpu=False, cpu_num_threads=4,
                                              bert_model_cache_dir=cache)

    def render(self, voice, folder, text, speed):
        import soundfile as sf
        from voicevox_engine.model import AudioQuery

        current = self.catalog.current
        if current != voice:
            if current:
                self.engine.unload_model(current.model)
            self.catalog.select(voice, folder)
        style = voice.speaker
        query = AudioQuery(
            accent_phrases=self.engine.create_accent_phrases(text, style, True),
            speedScale=speed, pitchScale=0.0, volumeScale=.54, intonationScale=1.0,
            tempoDynamicsScale=1.03, prePhonemeLength=.12, postPhonemeLength=.20,
            pauseLength=None, pauseLengthScale=1, outputSamplingRate=self.engine.default_sampling_rate,
            outputStereo=False, kana=text,
        )
        data = self.engine.synthesize_wave(query, style, False)
        out = BytesIO()
        sf.write(out, data, self.engine.default_sampling_rate, format="WAV", subtype="PCM_16")
        return out.getvalue()


def serve(folder, engine, temp, output):
    from japanese_bank import VOICES, KOKORO_FILES, pack_file, verify

    aivis = kokoro = None
    for line in sys.stdin.buffer:
        try:
            name, text, speed = json.loads(line)
            voice = VOICES[name]
            if not 0.7 <= speed <= 1.4 or not text.strip():
                raise ValueError("Invalid speech request")
            if voice.engine == "AivisSpeech":
                if not aivis:
                    aivis = _Aivis(engine, temp)
                raw = aivis.render(voice, folder, text, speed)
            elif voice.engine == "Kokoro":
                if not kokoro:
                    for file, digest in KOKORO_FILES.items():
                        verify(pack_file(folder, "models/kokoro-ja/" + file), digest)
                    from kokoro_ja import JapaneseKokoro
                    kokoro = JapaneseKokoro(folder / "models/kokoro-ja")
                raw = kokoro.render(text, speed)
            else:
                raise ValueError("Unsupported voice")
            output.write(b"WAV " + base64.b64encode(raw) + b"\n")
        except Exception:
            output.write(b"ERR\n")
        output.flush()


if __name__ == "__main__":
    # All imports come from this project or the separately installed engine, never the asset directory.
    logging.disable(logging.CRITICAL)
    sys.addaudithook(_offline)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as output:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        sys.stdout = sys.stderr
        serve(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), output)
