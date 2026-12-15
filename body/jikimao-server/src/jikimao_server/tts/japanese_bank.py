"""Public metadata for the optional Japanese voice pack. No imported character can supply a model or command."""
from dataclasses import dataclass
import hashlib
from pathlib import Path


SAMPLES = {
    "a": "おかえり。あの子、前は隠れてたのに、今日は自分から助けに行ったね。",
    "b": "ねえ、もう一話だけ。一緒に見よ？　約束だにゃ。",
}


@dataclass(frozen=True)
class Voice:
    label: str
    style: str
    engine: str
    credit: str
    terms: str
    speaker: int | str
    speaker_uuid: str
    model: str = ""
    sha256: str = ""
    local_id: int = 0
    rate: float = 1.0
    intonation: float = 1.0


_TAKOE = "请注明项目、软件和角色。模型不得原样转发，使用时另须遵守内容限制。"
_ACML = "ACML 1.0，按作者建议署名。不得冒充本人或官方。"
_VV = "请保留 VOICEVOX 和角色署名，另须遵守该角色的使用条款。"

VOICES = {
    "kono": Voice("葉土此", "明亮日常", "AivisSpeech", "Tαkoe:AivisSpeech:葉土此", _TAKOE,
                  676340768, "95a51a15-2522-4efc-ae8f-604200b5205d", "d200a39c-7c0f-4e03-a947-b3f0cb8d3d6b",
                  "41178f13bdba689328188ce7cbf7f1e1f1a0e0985d837a2455f24884b190c20b"),
    "lida": Voice("リダ", "轻声撒娇", "AivisSpeech",
                  "リダ https://youtube.com/channel/UC2tX473Zo09ZCnhAUNdAvjA/join",
                  "须保留署名和频道链接。模型禁止转发、转让或用于训练。请避免暴力及性内容。",
                  1349521256, "91da0c59-3207-43d6-8d08-775376a46a7e", "446d2053-14ca-4b68-897c-380faf555b59",
                  "4be5f80d42295231d6014ad39e96b5449b82d8f43cd6c1d46f2f3f087971f556", 8),
    "moe": Voice("もえ", "活泼轻快", "AivisSpeech", "もえ · 声は(x.com/dopoiro)のAI", _ACML,
                 113804962, "47ddff3b-10b4-48e8-8d5d-692461fa7f96", "9a7feb22-b6f3-4f79-92d9-26849e063fa1",
                 "0798eb70b4fa04bf5e1a92adb8bf17253f3b8094bff3356f7fbaf67daff9fe00", 2),
    "emi": Voice("黄金笑", "明快高音", "AivisSpeech", "Tαkoe:AivisSpeech:黄金笑", _TAKOE,
                 1618811328, "28d5b66f-b62a-4bf4-868f-1782db0453b7", "734c12b6-eaf2-4dbd-8596-8663c72d2afa",
                 "b93d4261ba8bedf0122d0367e86626ad926dece3cfa6c9d677b0dd5738a41f3a"),
    "sumire": Voice("すみれ", "柔和快语", "AivisSpeech", "すみれ · 声は(x.com/dopoiro)のAI", _ACML,
                    1038680256, "aff97ba9-4f94-46b4-b70a-363384e219ff", "2ff1c526-27d4-4eeb-b069-4207ae5fe259",
                    "bbabdf49ee939c3c64408fd88b366fa983f6b74452b1f26718fec57dae0ec4c5"),
    "kanae": Voice("金苗（かなえ）", "轻快舒展", "AivisSpeech", "AI声優-金苗 ＋ AivisSpeech",
                   "请保留署名。禁止修改或再分发模型，禁止成人分级用途。对外集成需另查许可。",
                   1238228482, "08845b19-25d5-4f7e-b88f-b04acc80320d", "1a322ad9-6b7e-4a6d-8d0b-c4cd264538dc",
                   "55902de847a60c3d91c36d4977783be6b36f74730bbae286c36186e7d7b6518b", 2),
    "kanon": Voice("花音", "俏皮上扬", "AivisSpeech", "AivisSpeech:花音 · MAHOPROGRAM", _ACML,
                   1325133120, "b1ca560f-f212-4e67-ab7d-0a4f5afb75a8", "a670e6b8-0852-45b2-8704-1bc9862f2fe6",
                   "557984929a6a14ace0cfb1e2456a4c2f022653b55fe35cc8c2473e52723be394"),
    "sakurane": Voice("桜音", "明亮舒缓", "AivisSpeech", "AivisSpeech:桜音 · MAHOPROGRAM", _ACML,
                      376644064, "91e8582b-daf8-4eb8-9d34-7cffae50d93f", "3328da9a-8124-4619-a853-f7fc2f37889f",
                      "cac25db744778904c96f9373dc1105f66a3cf84596309811ca2874a0733552b3"),
    "shiroka": Voice("雪降白華", "轻柔收尾", "AivisSpeech", "Tαkoe:AivisSpeech:雪降白華", _TAKOE,
                     39609888, "fc8364e0-e1c2-4197-b475-58f5e9de143f", "37e49039-522f-4608-b8d6-fc6716ada80e",
                     "84fac1f53a1cde3faac1dd4f9182c978994fb3b69080d02eae306c6b5d151db3"),
    "iltan": Voice("あいえるたん", "柔和上扬", "VOICEVOX", "VOICEVOX:あいえるたん",
                   "须保留署名，禁止成人内容等用途。", 68, "dda44ade-5f9c-4a3a-9d2c-2a976c7476d9",
                   rate=1.04, intonation=1.035),
    "hanamaru": Voice("満別花丸", "俏皮甜声", "VOICEVOX", "VOICEVOX:満別花丸", _VV,
                      72, "287aa49f-e56b-4530-a469-855776c84a8d", rate=1.04, intonation=.94),
    "yurei": Voice("ユーレイちゃん", "绵软撒娇", "VOICEVOX", "VOICEVOX:ユーレイちゃん(CV:神崎零)",
                   "个人非商用请署名。法人及一般商业用途需另获许可。",
                   103, "462cd6b4-c088-42b0-b357-3816e24f112e", rate=1.06, intonation=1.025),
    "metan": Voice("四国めたん", "清楚甜声", "VOICEVOX", "VOICEVOX:四国めたん", _VV,
                   0, "7ffcb7ce-00ec-4bdc-82cd-45a8889e43ff", rate=1.035),
    "sayo": Voice("小夜/SAYO", "温和慢语", "VOICEVOX", "VOICEVOX:小夜/SAYO", _VV,
                  46, "a8cc6d22-aad0-4ab8-bf1e-2f843924164a", rate=1.05, intonation=1.045),
    "alpha": Voice("Kokoro · Alpha", "平缓对照", "Kokoro", "Kokoro-82M · hexgrad / ONNX Community · jf_alpha",
                   "Apache-2.0。采用简化的本地日语读音转换，部分词可能读得不准。", "jf_alpha", "jf_alpha"),
}

KOKORO_FILES = {
    "jf_alpha.bin": "56b479360aad9f367aeb8cef908f9201cf48b4555e488c5f4590c9dfcd978bb6",
    "model_quantized.onnx": "fbae9257e1e05ffc727e951ef9b9c98418e6d79f1c9b6b13bd59f5c9028a1478",
    "vocab.json": "2f463e209782e9a97c84c29bb7e6267a5eb9569db525e6b83d170d4a5ff73721",
}


def pack_file(folder: Path, relative: str) -> Path:
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError("Invalid voice asset path")
    return path


def verify(path: Path, digest: str) -> None:
    with path.open("rb") as f:
        checksum = hashlib.sha256()
        while chunk := f.read(1024 * 1024):
            checksum.update(chunk)
        actual = checksum.hexdigest()
    if actual != digest:
        raise ValueError("Unexpected voice model version or checksum")
