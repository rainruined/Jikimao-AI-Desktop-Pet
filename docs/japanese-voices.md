# 日语女声包

在「声线」面板的「日语女声包」里选一个名字，分别点「日常对话」和「撒娇 · にゃ」。再点正在播放的按钮即可停止。切换名字后可以用同一句话对比，试听不会写入角色设置。

- **日常对话**　おかえり。あの子、前は隠れてたのに、今日は自分から助けに行ったね。
- **撒娇 · にゃ**　ねえ、もう一話だけ。一緒に見よ？　約束だにゃ。

初次对比建议使用 1.00× 语速。已有本机样音时，原速试听直接播放样音。更改语速或缺少样音时，程序会调用本机引擎重新合成。预制试听经过响度对齐，实时合成的响度和停顿可能稍有差异。声包不会整体升调或自动给每句话加「にゃ」。

点「应用声线」后，程序会用另一句问候验证实时合成，成功后才保存到当前角色。从下一轮日语对话和触摸开始使用。第一次加载可能要等几十秒。想换回原来的声线，点「切换到其他声线」选回它，再点「应用声线」。如果要恢复项目默认值，点「恢复默认值」后也需要应用。

花音、桜音和雪降白華都使用标准风格（ノーマル）。想比较三者，可以听第二句的「約束だにゃ」。花音在句尾上扬，桜音停顿较长，雪降白華收尾更轻。三者可分别启用，加入选项不会切换当前角色的声线。

## 安装范围

声包是可选项。源代码仓库不附模型、样音或本机路径。未安装时原有声线和默认值保持不变。请从各作者页面按许可取得模型，只启用需要的条目。

程序按以下顺序寻找声包目录。

1. 环境变量 `JIKIMAO_JAPANESE_VOICES` 指定的绝对目录。
2. 项目内 `.runtime/voices/japanese/pack.local.json` 的 `assets` 字段。支持绝对路径或相对于该文件的目录。例如 `{"assets":"../../my-voices"}`。
3. 项目内 `.runtime/voices/japanese/`。

声包根目录下的 `voices.json` 是 UTF-8 JSON 数组。最小示例 `[{"id":"iltan"},{"id":"metan"}]` 只需要本机 VOICEVOX。只识别下表中的编号，清单中自带的路径、命令和下载链接均不用于运行。

```text
voices.json
samples/
  iltan-a.wav
  iltan-b.wav
models/
  <Aivis 模型 UUID>.aivmx
  kokoro-ja/
    model_quantized.onnx
    jf_alpha.bin
    vocab.json
```

`samples/` 可省略。样音按 `<编号>-a.wav` 和 `<编号>-b.wav` 命名，使用 16 位单声道 PCM WAV，单段不超过 2 MB。只放入来源可信且已获准使用的样音。

### 本机引擎

- **VOICEVOX**　沿用桌宠的本机 HTTP 服务，默认 `http://127.0.0.1:50021`。列表显示已启用的条目。实际合成前会核对说话人的 UUID 和风格编号，缺少该模型时无法应用。请在引擎中安装对应的官方 VVM 模型，参阅 [VOICEVOX 模型及角色使用条款](https://github.com/VOICEVOX/voicevox_vvm/blob/main/README.md)。
- **AivisSpeech**　复用已安装的 Windows 版 [AivisSpeech Engine](https://github.com/Aivis-Project/AivisSpeech-Engine) 1.3.1。默认根目录为 `.runtime/aivis/`，可用 `JIKIMAO_AIVIS_HOME` 指向可信安装的绝对路径。根目录应有 `AivisSpeech-Engine-1.3.1/.venv/Scripts/python.exe` 和准备好的 `data/BertModelCaches/`，其中包括日语 DeBERTa ONNX 与 tsqyomi 缓存。下表的九款 AivisSpeech 模型均为 1.0.0 版，文件名使用各模型页面网址末尾的 UUID 加 `.aivmx`。无需把模型导入正在运行的 AivisSpeech。
- **Kokoro**　只启用日语女声 `jf_alpha`。借用上述 Python 环境中的 ONNX Runtime、NumPy 和 pyOpenJTalk，无需 BERT 缓存。将[此版本的 ONNX 模型](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX/tree/1939ad2a8e416c0acfeecc08a694d14ef25f2231)里 `onnx/model_quantized.onnx` 与 `voices/jf_alpha.bin` 放入 `models/kokoro-ja/`。从 [Kokoro 原始配置](https://huggingface.co/hexgrad/Kokoro-82M/resolve/f3ff3571791e39611d31c381e3a41a3af07b4987/config.json) 提取 `vocab`，按下方代码保存。此处采用简化的本地日语读音转换，专有名词等可能读得不准。

```python
from pathlib import Path
import json

config = json.loads(Path("config.json").read_text(encoding="utf-8"))
text = json.dumps(config["vocab"], ensure_ascii=False, indent=2)
Path("vocab.json").write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
```

AivisSpeech 和 Kokoro 在独立的本机 CPU 进程中串行合成，闲置约五分钟后释放。程序不会自动下载缺少的文件。模型加载前按 [japanese_bank.py](../body/jikimao-server/src/jikimao_server/tts/japanese_bank.py) 校验固定版本的 SHA-256。版本不同或校验失败时，先检查下载来源和文件完整性。该声包不会在失败时切换到系统语音或在线接口。

## 署名与许可

下表供个人离线选声时核对。公开使用合成音频、商用、将声线集成进分发版本或转发模型前，应分别阅读相应授权。角色形象的许可也需另行核对。请勿把本机声包目录或路径配置提交到公共仓库。

| 编号 | 来源与风格 | 署名 | 使用范围及原文 |
| --- | --- | --- | --- |
| `kono` | [葉土此_T2モデル](https://hub.aivis-project.com/aivm-models/d200a39c-7c0f-4e03-a947-b3f0cb8d3d6b) · ノーマル | `Tαkoe:AivisSpeech:葉土此` | Tαkoe 自定义许可。需注明项目、引擎和角色，禁止原样转发模型，另有内容限制。 |
| `lida` | [リダ / Lida（感情表現モデル）](https://hub.aivis-project.com/aivm-models/446d2053-14ca-4b68-897c-380faf555b59) · キュート | `リダ https://youtube.com/channel/UC2tX473Zo09ZCnhAUNdAvjA/join` | 需保留リダ署名和频道链接。不得转发或转让模型、用于训练、暴力或性内容。 |
| `moe` | [もえ(現実20代女子AIボイチェン@リアボVC公式モデル)](https://hub.aivis-project.com/aivm-models/9a7feb22-b6f3-4f79-92d9-26849e063fa1) · uresii_uresii | `もえ · 声は(x.com/dopoiro)のAI` | ACML 1.0 署名可选，此处按作者建议保留。不得冒充本人或官方，不得损害说话人形象。 [许可](https://github.com/Aivis-Project/ACML/blob/master/ACML-1.0.md) |
| `emi` | [黄金笑_T2モデル](https://hub.aivis-project.com/aivm-models/734c12b6-eaf2-4dbd-8596-8663c72d2afa) · ノーマル | `Tαkoe:AivisSpeech:黄金笑` | Tαkoe 自定义许可。需注明项目、引擎和角色，禁止原样转发模型，另有内容限制。 |
| `sumire` | [すみれ(現実20代女子AIボイチェン@リアボVC公式モデル)](https://hub.aivis-project.com/aivm-models/2ff1c526-27d4-4eeb-b069-4207ae5fe259) · ノーマル | `すみれ · 声は(x.com/dopoiro)のAI` | ACML 1.0 署名可选，此处按作者建议保留。不得冒充本人或官方，不得损害说话人形象。 [许可](https://github.com/Aivis-Project/ACML/blob/master/ACML-1.0.md) |
| `kanae` | [金苗(かなえ)](https://hub.aivis-project.com/aivm-models/1a322ad9-6b7e-4a6d-8d0b-c4cd264538dc) · うきうき | `AI声優-金苗 ＋ AivisSpeech` | 须标明 AI声優-金苗 和软件名。禁用于成人分级作品，禁止修改、再分发模型。对外集成需另核许可。 [许可](https://aiseiyou.com/) |
| `kanon` | [花音](https://hub.aivis-project.com/aivm-models/a670e6b8-0852-45b2-8704-1bc9862f2fe6) · ノーマル | `AivisSpeech:花音 · MAHOPROGRAM` | 作者标注为研发试作。ACML 1.0 署名可选，此处保留来源。禁止冒充或误导，分享模型应附许可。 [许可](https://github.com/Aivis-Project/ACML/blob/master/ACML-1.0.md) |
| `sakurane` | [桜音](https://hub.aivis-project.com/aivm-models/3328da9a-8124-4619-a853-f7fc2f37889f) · ノーマル | `AivisSpeech:桜音 · MAHOPROGRAM` | 作者标注为研发试作。ACML 1.0 署名可选，此处保留来源。禁止冒充或误导，分享模型应附许可。 [许可](https://github.com/Aivis-Project/ACML/blob/master/ACML-1.0.md) |
| `shiroka` | [雪降白華_T3モデル](https://hub.aivis-project.com/aivm-models/37e49039-522f-4608-b8d6-fc6716ada80e) · ノーマル | `Tαkoe:AivisSpeech:雪降白華` | Tαkoe 自定义许可。需注明项目、引擎和角色，禁止原样转发模型，另有内容限制。 |
| `iltan` | [あいえるたん](https://voicevox.hiroshiba.jp/product/aierutan/) · ノーマル · 68 | `VOICEVOX:あいえるたん` | 使用时须署名。许可包含用作其他角色配音，禁止成人内容及部分特定用途。 [许可](https://www.infiniteloop.co.jp/special/iltan/terms/) |
| `hanamaru` | [満別花丸](https://voicevox.hiroshiba.jp/product/manbetsu_hanamaru/) · ぶりっ子 · 72 | `VOICEVOX:満別花丸` | 使用合成语音时请保留 VOICEVOX 及角色署名，另须遵守角色条款。 [许可](https://100hanamaru.wixsite.com/manbetsu-hanamaru/rule) |
| `yurei` | [ユーレイちゃん](https://voicevox.hiroshiba.jp/product/yureichan/) · 甘々 · 103 | `VOICEVOX:ユーレイちゃん(CV:神崎零)` | 保留署名，仅按个人非商用途径核对。公司和通常商业用途需另获许可。 [许可](https://u-stella.co.jp/voicevox-ure-chan-tucumo-terms-of-use/) |
| `metan` | [四国めたん](https://voicevox.hiroshiba.jp/product/shikoku_metan/) · あまあま · 0 | `VOICEVOX:四国めたん` | 使用合成语音时请保留 VOICEVOX 及角色署名，另须遵守角色条款。 [许可](https://zunko.jp/con_ongen_kiyaku.html) |
| `sayo` | [小夜/SAYO](https://voicevox.hiroshiba.jp/product/sayo/) · ノーマル · 46 | `VOICEVOX:小夜/SAYO` | 使用合成语音时请保留 VOICEVOX 及角色署名，另须遵守角色条款。 [许可](https://316soramegu.wixsite.com/sayo-official/guideline) |
| `alpha` | [jf_alpha](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md#japanese) · jf_alpha | `Kokoro-82M · hexgrad / ONNX Community · jf_alpha` | Apache-2.0 模型。使用日语女声 jf_alpha，日语前端为本地简化实现。 [许可](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX) |

## 开发验证

`GET /api/jkm/voice` 返回 `japanese_voices`。`POST /api/jkm/voice/preview?line=a` 和 `?line=b` 接收同一个选择对象，例如 `{"provider":"japanese","voice":"kono","language":"ja","speed":1.0}`。向 `POST /api/jkm/voice` 提交该对象才会验证并保存到当前角色。测试使用临时角色和合成文本，参见 [语音包回归测试](../body/jikimao-server/tests/test_japanese_pack.py)。
