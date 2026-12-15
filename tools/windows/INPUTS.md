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

语音文件逐个优先复用 `body/jikimao-server/models/` 中同名且 SHA-256 正确的文件。缺失或摘要不符时才使用缓存内的 `models/`，源码中的文件保持原样。识别词表和模型共用一个归档，缺任意一项时只下载一次，先验证归档，再读取所需文件逐项验证。脚本不会获取私有立绘、Live2D Core 或其他角色资源。

要把缓存带到另一台电脑，请将复用自源码目录的语音文件也按表中路径带过去，并在目标源码目录再次运行 `--offline`。

## 校验失败时

脚本读取同目录 `build.py` 中锁定的 SHA-256。下载先写入缓存内的独立临时目录，全部验证通过后再逐项放入目标位置。已有同名文件的摘要不符时脚本会保留文件并报错。可换用空缓存目录，或核实来源并备份冲突文件后重试。手动放入的文件要保留上游原始字节，包括许可证的换行符。
