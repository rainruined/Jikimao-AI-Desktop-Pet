# 准备 Windows 构建输入

在源码根目录用 Python 3.10 或更新版本执行。脚本只用标准库，缓存可放在源码目录外。构建时给 `build.py` 传同一个 `--inputs` 路径。

```powershell
$inputs = 'D:\BuildCache\Jikimao'
python -B tools/windows/prepare_inputs.py --inputs "$inputs"
python -B tools/windows/prepare_inputs.py --inputs "$inputs" --offline
```

第一条命令校验已有文件，只从官方上游获取缺少的公开文件。第二条命令只读复查，不联网、不创建目录。全部通过时返回 0，缺失、校验失败或下载中断时返回非零。可先用 `--offline` 查看缺项。

## 缓存与来源

| 相对 `--inputs` 的位置 | 来源 |
| --- | --- |
| `electron-v45.7.0-win32-x64.zip` | [Electron v45.7.0](https://github.com/electron/electron/releases/tag/v45.7.0) |
| `nsis-3.13.zip` | [NSIS 3.13](https://sourceforge.net/projects/nsis/files/NSIS%203/3.13/) |
| `loguru.txt`、`onnxruntime.txt`、`vad-web.txt`、`colord.txt`、`FunASR.txt`、`Silero-VAD.txt`、`3D-Speaker.txt`、`sherpa-onnx.txt` | 各项目的官方仓库。脚本的 `LICENSES` 列出固定版本或提交和原始文件路径。 |
| `models/asr-models/tokens.txt` 和 `models/asr-models/model.int8.onnx` | [sherpa-onnx SenseVoice 2024-07-17 INT8 包](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html) |
| `models/speaker/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx` | [sherpa-onnx 说话人识别模型](https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models) |
| `voice-inputs/` | [通用语音清单](voice_inputs.json)锁定 [Kokoro 82M](https://huggingface.co/onnx-community/Kokoro-82M-v1.0-ONNX)、10 份公开音色、ONNX Runtime、日英中读音数据和 x64 运行库。 |
| `voice-inputs/bii/` 和 `voice-inputs/voicevox_…` | [猫使ビィ清单](bii_inputs.json)锁定 VOICEVOX Core、专用 ONNX Runtime 和 `13.vvm`。只在界面提供标准音色 58。 |
| `voice-inputs/brat/` | [Grok 酱清单](brat_inputs.json)锁定 0.6B Q8 模型、包含参考编码器的投影文件、llama.cpp 的 CPU 运行文件及调速组件。来源见 [Brat-notices.txt](Brat-notices.txt)。 |

语音识别和声纹文件优先复用 `body/jikimao-server/models/` 中同名且 SHA-256 正确的文件。缺失或摘要不符时才使用缓存内的 `models/`，源码中的文件保持原样。识别词表和模型共用一个归档，缺任意一项时只下载一次，先验证归档，再读取所需文件逐项验证。脚本不会获取私有立绘或 Live2D Core。

离线朗读通过清单单独准备。构建时只解出列出的文件，逐个核对摘要，不执行下载的安装脚本。`msvc_runtime` 归档只提供未经修改的微软 x64 DLL 和再发行说明，不安装其中的 Python 包。分发前请核对 [Visual Studio 2022 再发行条件](https://learn.microsoft.com/en-us/visualstudio/releases/2022/redistribution)。

Grok 酱清单中 `url` 为空的五个文件来自源码的 `tools/windows/samples/`，包括一段由文字设计的角色参考音、三句固定体验台词和一段试听。构建和导出源码时再次核验每个文件的路径和 SHA-256。声音输入、录制的声纹、私有声库和本机配置都不参与构建。

要把缓存带到另一台电脑，请将复用自源码目录的语音文件也按表中路径带过去，并在目标源码目录再次运行 `--offline`。

## 校验失败时

脚本读取同目录 `build.py` 中锁定的 SHA-256。下载先写入缓存内的独立临时目录，全部验证通过后再逐项放入目标位置。已有同名文件的摘要不符时脚本会保留文件并报错。可换用空缓存目录，或核实来源并备份冲突文件后重试。手动放入的文件要保留上游原始字节，包括许可证的换行符。
