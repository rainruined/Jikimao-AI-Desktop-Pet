"""Shared kana conversion and the optional Aivis environment's Kokoro audition.

The audition uses jf_alpha. The portable worker only imports the kana converter.
Phoneme inventory: https://github.com/hexgrad/misaki/blob/main/misaki/cutlet.py
"""
import io
import json
import re
import wave

import numpy as np

RATE = 24000
_PUNCT = dict(zip("、。？！・…，．", ",.?!,…,."))
_ROWS = {
    "アイウエオ": "", "カキクケコ": "k", "サシスセソ": "s",
    "タチツテト": "t", "ナニヌネノ": "n", "ハヒフヘホ": "h",
    "マミムメモ": "m", "ラリルレロ": "ɾ", "ガギグゲゴ": "ɡ",
    "ザジズゼゾ": "ʣ", "ダヂヅデド": "d", "バビブベボ": "b", "パピプペポ": "p",
}
_IPA = {kana: c + vowel for row, c in _ROWS.items() for kana, vowel in zip(row, "aiɯeo")}
for _char in "キギミリビピ":
    _IPA[_char] = _IPA[_char][0] + "ʲi"
_IPA.update(dict(シ="ɕi", ス="sɨ", ジ="ʥi", ズ="zɨ", チ="ʨi", ヂ="ʥi", ツ="ʦɨ", ヅ="zɨ",
                 ニ="ɲi", ヒ="çi", フ="ɸɯ", ヤ="ja", ユ="jɯ", ヨ="jo", ワ="βa", ヲ="o",
                 ン="ɴ", ッ="ʔ", ヴ="vɯ", ヮ="βa", ヰ="i", ヱ="e", ヵ="ka", ヶ="ke"))
_IPA["ー"] = "ː"
_SMALL = dict(zip("ャュョァィゥェォ", "aɨoaiɯeo"))


def _word(kana):
    seq = []
    for ch in kana.replace("’", "").replace("'", ""):
        if ch in _SMALL and seq and seq[-1][-1] in "aiɯɨeo":
            previous = seq.pop()
            onset = previous[:-1]
            if onset in ("t", "d") and ch in "ィュ":
                onset += "ʲ"
            elif previous == "ɯ" and ch != "ゥ":
                onset = "β"
            elif previous == "i" and ch == "ェ":
                onset = "j"
            elif not onset:
                seq.append(previous)
            seq.append(onset + _SMALL[ch])
        elif ch in _IPA:
            seq.append(_IPA[ch])
        elif ch in _SMALL:
            seq.append(_SMALL[ch])
        elif ch not in " 　":
            raise ValueError(f"Unsupported kana {ch!r}")
    return re.sub("ɴ(?=[kɡ])", "ŋ", re.sub("ɴ(?=[mpb])", "m", "".join(seq)))


def phonemes(text):
    import pyopenjtalk

    parts = []
    for token in pyopenjtalk.run_frontend(text):
        s = token["string"]
        if s in _PUNCT or s in ",.?!":
            if parts:
                parts[-1] += _PUNCT.get(s, s)
        elif token["mora_size"] > 0:
            parts.append(_word(token["pron"]))
    return re.sub(r"ʔ +", "ʔ", " ".join(parts))


class JapaneseKokoro:
    def __init__(self, model):
        import onnxruntime as ort

        cfg = ort.SessionOptions()
        cfg.intra_op_num_threads = 4
        cfg.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(str(model / "model_quantized.onnx"),
            sess_options=cfg, providers=["CPUExecutionProvider"])
        self.voice = np.fromfile(model / "jf_alpha.bin", dtype="<f4").reshape(510, 1, 256)
        self.vocab = json.loads((model / "vocab.json").read_text("utf-8"))

    def _infer(self, ipa, speed):
        ids = np.array([[0] + [self.vocab[t] for t in ipa] + [0]], np.int64)
        return self.sess.run(["waveform"], {"input_ids": ids, "style": self.voice[len(ipa)],
                           "speed": np.array([speed], np.float32)})[0].ravel()

    def render(self, text, speed=1.0):
        ipa = phonemes(text)
        if not ipa.strip(" ,.!?…"):
            raise ValueError("No Japanese phonemes")
        parts = []
        while len(ipa) >= len(self.voice):
            end = max(ipa.rfind(c, 120, 500) for c in ".,?! ")
            end = end + 1 if end > 0 else 500
            parts.append(self._infer(ipa[:end].strip(), speed))
            ipa = ipa[end:].strip()
        if ipa:
            parts.append(self._infer(ipa, speed))
        samples = np.concatenate(parts)
        peak = np.max(np.abs(samples))
        if not np.isfinite(peak) or peak < .01:
            raise ValueError("Silent or non-finite audio")
        audio = np.pad(samples * (0.55 / peak), (int(RATE * .12), int(RATE * .2)))
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setparams((1, 2, RATE, 0, "NONE", "NONE"))
            wf.writeframes(np.rint(audio * 32767).astype("<i2").tobytes())
        return buf.getvalue()
