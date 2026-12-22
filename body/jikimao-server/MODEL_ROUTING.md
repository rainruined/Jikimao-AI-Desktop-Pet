# 极其猫模型分配

## Grok 直连

角色直接连接 `https://api.x.ai/v1` 且选用 `grok-4.7` 或 `grok-4.7-latest` 时，聊天、识图及已授权的陪看、偷看和触摸回复使用 `reasoning_effort=low`。[Grok 4.7 的推理档位](https://docs.grok.com/developers/model-capabilities/text/reasoning)默认是 high，最低可选 low。自定义接口、反代和其他模型保留各自的设置。

Grok 4.7 前台请求默认最多等 60 秒获取第一段正文或工具调用，首段一到就继续。可设置 `JIKIMAO_GROK_FIRST_CHUNK_TIMEOUT` 单独调整。已有的 `JIKIMAO_FIRST_CHUNK_TIMEOUT` 仍有效。超时会提示，不自动重发同一请求。工具执行和后续轮次另计。单独问候或请角色自我介绍时会保留人设，精简近期对话和工具列表。

## 每个角色的陪伴设置

在角色工坊切换角色后，打开「设置 & API」查看她的主模型、陪伴偏好、每日限额及响应耗时。未授权后台任务时，保存偏好不会自动授予权限。只有 Gemini 直连的后台才显示 Helium 陪看选项。默认角色沿用原有偏好和旧用量记录。其他角色从各自的设置与用量开始计数。同一角色换立绘不影响这些偏好。

## Gemini 直连与推理强度

[普通入口](../../preview-api.cmd)使用环境变量或设置里的密钥。[原配置直连入口](../../preview-api-local.cmd)仅在选择它时读本机原安装的官方 Gemini 配置，密钥只保留在后端内存。两者都使用[兼容接口](https://ai.google.dev/gemini-api/docs/openai)。应用连接开发版后端 12493，Google 直连无需本机代理。默认情况下关闭后台授权会暂停后台模型请求。独立配置了 JIKIMAO_PROXY 时，后台以该显式配置为准。

下表以默认主模型为前提。每格先写模型，再写推理强度。Lite 对应 [gemini-3.5-flash-lite](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)，Flash 对应 [gemini-3.8-flash](https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash)，Helium 对应 `gemini-helium`。模型可用性取决于账号权限。

| 任务 | 低消耗 | 均衡 | 高质量 |
|---|---|---|---|
| 短问候、简单单步请求 | Lite / minimal | Lite / minimal | 按日常对话 |
| 独立打开请求解析（兼容入口） | Helium / minimal | Helium / minimal | Helium / minimal |
| 日常对话、带图问答 | Flash / low | Flash / low | Flash / medium |
| 看番画面观察 | Lite / minimal | Lite / low | Flash / low |
| 自动吐槽（默认直连方案） | Helium / minimal | Helium / low | Helium / low |
| 日常整理 | Lite / low | Flash / medium | Helium / medium |
| 追番整理 | Lite / low | Flash / medium | Helium / high |
| 触摸和语音转写 | Lite / minimal | Lite / minimal | Lite / minimal |
| 获准的主动看屏 | Lite / minimal | Lite / minimal | Lite / low |
| 已开启的联网识别 | Flash / low | Flash / low | Flash / medium |

在“陪伴、模型与用量”选择任务的“自动”或允许的强度。可通过 JIKIMAO_CHAT_EFFORT、JIKIMAO_VISION_EFFORT 及后台 JIKIMAO_任务名_EFFORT 明确覆盖。环境变量优先，调整其他设置时会保留原来的本地偏好。手填后台模型按服务分别保存，只用地址散列区分服务。面板中的模型表示当前路由，实际采用的强度见“响应耗时”。服务丢弃或调整参数时，以服务端行为为准。

[Google 的强度说明](https://ai.google.dev/gemini-api/docs/thinking#thinking-levels)对不同模型有不同限制。3.8 Flash 不发送 minimal。未知模型、Grok、自定义地址和原代理不注入 Google 专用推理强度。明确设置主模型、手选聊天推理强度、高质量档或单模型档会保留对应选择。将 JIKIMAO_QUICK_REPLY 设为 0 可关闭快速回应。

想把日常文字聊天也换成 Helium，可以在 Gemini 直连设置里将主模型改成 `gemini-helium`。界面同时接受别名 `gemini-4-helium`。两者的文字聊天自动强度都为 `minimal`，可手选 low、medium 或 high。minimal 表示最低推理强度，服务端仍可能产生推理用量。以前手选的 `gemini-4-hydrogen` 仍可继续使用，支持 low、medium、high。

### 打开应用、目录、文件或网站

当前桌宠直接由本轮聊天模型调用打开工具，完整路径在本机解析。普通对话不会为了判断是否启动软件额外请求一次模型。

兼容入口单独调用打开意图解析时，默认 Gemini 直连优先用 `gemini-helium`，推理强度为 minimal，可用 `JIKIMAO_LAUNCH_EFFORT` 调整。单模型档和自定义模型沿用所选模型。这一步计入“响应耗时”中的 `launch`。默认模型在 9 秒内没有返回，或接口报告模型不可用、限流等错误时，用同一服务的 `gemini-3.8-flash` 补试一次，最多等 6 秒。模型判断无需操作、要求澄清或返回不合规的动作时，本轮停止执行。

### 看番时的分工

当前后台共用 Gemini 直连服务且使用默认 Flash 主模型时，自动档把发言切到 Helium。画面观察按表格走，插话单独选择模型。手填观察模型后自动档跟随该选择。JIKIMAO_WATCH_REPLY 可设 auto、observe 或 deep，分别表示自动、跟随观察、直连优先 Helium。用户明确指定的 Hydrogen、代理、自定义服务和单模型方案仍保留自身选择。直连 Helium 在收到有效内容前遇到模型不可用、超时等可回退错误时，可以用同一服务的 Flash 补试。观察、发言和重试都计入 watch 的本机次数。

JIKIMAO_WATCH_FACTS=1 允许陪看时按已确认的片名查询公开制作资料，默认关闭。该选项与联网辨认角色 JIKIMAO_WATCH_AUTO_CAST 分开。参见[资料范围与发言时机](WATCH_MEMORY.md)。

### 如何决定走哪条路径

- 普通聊天按本轮输入选模型。典型问候、简单搜索和提醒可以使用 Lite。混合指令、记忆问题、图像、录音、看番期间和需要情绪理解的输入继续用主模型。
- 快速请求等到首段最长 6 秒。首段前出现传输故障、超时、异常空流或服务端错误，至多用同一接口的主模型补试一次。已收到有效内容后不重放。HTTP 4xx 不自动重试。工具必须带结束标志、完整参数及不重复的调用 ID。
- 开始对话时固定模型客户端，工具执行后的下一次请求沿用同一服务。后台操作单独解析模型与授权。未把前后台指向同一服务时，画面观察结果可以触发前台发言，整段聊天不会跟随观察任务转移。
- 原生搜索使用 Google generateContent，单独设置 x-goog-api-key。联网认人默认关闭。JIKIMAO_NATIVE_SEARCH=0 可禁用搜索。AGY 入口单独运行，不进入上述路由。
- 工具探测和端到端测试见[延迟与 token 实测](../../docs/latency.md)。tools/probe_api.py 的 --gemini 与 --grok 仅用虚构短对话，--local-config 仅接受原版本机 8317 地址。三者只选其一。请勿在命令行或仓库里写入密钥。

## 自定义接口与原版代理

原版入口保留本地代理地址和低消耗档。支持用户指定的 OpenAI 兼容 API，也可连接已授权的 CLIProxy。下表中的模型名称沿用原本地代理的别名，实际可用性、能力和计费取决于所选服务。

## 直接连接 OpenAI 兼容 API

安装版首次使用时选择云端 API、本机部署或 CLIProxy。云端 API 需要 HTTPS 根地址、该地址的密钥和模型名。本机模型请填写回环地址和端口，按服务要求选填密钥。切换地址时不会自动带入上一服务的密钥。根地址可包含路径前缀，请勿附加 `/chat/completions`、账号密码、查询参数或片段。

安装版默认关闭后台模型请求，也不会自动使用开发环境里的代理和密钥。需要看番、转写或记忆整理时，可在设置里授权当前接口处理后台任务。开启前先确认服务可以接收相关画面、音频和记忆。CLIProxy 仅用于前台对话。

### 开发版环境变量

开发版可在启动服务的 PowerShell 窗口显式指定后台接口和模型。

```powershell
$env:JIKIMAO_PROXY = 'https://api.example.invalid/v1'
$env:JIKIMAO_SINGLE_MODEL = 'your-model-name'
```

将示例替换为实际端点与模型名。完成设置后从同一窗口启动，已有进程需重启以继承新的环境变量。

- 原版开发入口保留 `http://127.0.0.1:8317/v1`。配置云端或自定义接口后，若未授权后台且未显式设置后台接口，后台模型请求暂停。本机模型关闭后台授权时也会暂停请求。
- 后台优先使用 `JIKIMAO_KEY`。若未设置，仅在与桌宠配置端点相同时复用配置密钥。前台只有在显式设置的 `JIKIMAO_PROXY` 匹配时才优先使用 `JIKIMAO_KEY`。不要把密钥写入项目源文件。环境密钥不会写入桌宠配置。
- 匹配时忽略主机名大小写与末尾斜杠，协议、端口和路径须相同。前台切换到其他端点时，未重新填写密钥会清空原配置密钥。更新立即应用到后续请求。
- 新端点默认沿用同端点的界面主模型。端点不同时，请显式设置单模型或每项任务模型。新端点不会自动套用原本地代理的模型或回退别名。
- 常规任务调用 `/chat/completions`。视觉、音频和工具调用仍依赖服务实际能力。Google 原生搜索使用 `/v1beta/models/{model}:generateContent`，仅原本地端点的内置别名默认启用。确认自定义端点同时支持此协议、Bearer 鉴权及搜索工具后，可设 `JIKIMAO_NATIVE_SEARCH=1`。设为 `0` 可停用此原生接口，独立的番剧资料来源不受此开关控制。

## CLIProxy 与授权范围

在向导或设置里选择 CLIProxy 时，每次应用都要重新确认风险。只接受 `http://127.0.0.1:8317/v1`，不能同时开启后台任务。本机代理可能把对话转发到第三方，涉及隐私、账户权限和费用风险。请自行核实代理来源、上游授权和计费方式。无法确认时请选择官方 API 或本机模型。

使用 CLIProxy 时，仅支持用户自行配置、获上游授权用于这类请求的兼容端点。模型分配模块不内置 OAuth 登录或令牌，不提供订阅共享。启用前请确认端点、模型别名和回退模型对应的上游都允许这种调用。协议兼容本身不能证明授权。

按 [Google Antigravity 官方 FAQ](https://antigravity.google/docs/faq/)，第三方界面可通过 ACP 等受支持的方式调用未修改的官方运行时，也可在其允许的范围内使用无界面 CLI、工具和子代理。这些方式与这里的模型分配相互独立。`agy` 不作为本模块的推理后端。

请遵守 [Google Antigravity 服务条款](https://antigravity.google/terms/) 和 [官方 FAQ](https://antigravity.google/docs/faq/)。请勿将 Antigravity 的 OAuth 凭据或订阅权益交给外部软件直接调用，或将官方运行时改造成对外提供推理的代理。禁止共享或转售账号、订阅权益。无法确认上游授权时，请勿使用该端点。

## 启动设置

在启动服务的同一个 PowerShell 窗口选择档位，然后按原方式启动。

```powershell
$env:JIKIMAO_MODEL_PROFILE = 'balanced'
```

## 原版代理的档位和任务

| 任务 | low（默认） | balanced | quality | 单项环境变量 |
| --- | --- | --- | --- | --- |
| 前台文字、无图语音 | 快速 | 快速 | Flash | `JIKIMAO_CHAT_MODEL` |
| 当前轮用户带图 | 快速 | Flash | 深度低档 | `JIKIMAO_VISION_MODEL` |
| 看番持续观察 | 快速 | 快速 | 深度低档 | `JIKIMAO_WATCH_MODEL` |
| 追番总结 | 快速 | 深度低档 | 深度 | `JIKIMAO_ANIME_SUMMARY_MODEL` |
| 日常记忆整理 | 快速 | 深度低档 | 深度 | `JIKIMAO_SUMMARY_MODEL` |
| 联网查资料 | Flash | Flash | Flash | `JIKIMAO_REVIEW_SEARCH_MODEL` |
| 偷看判断 | 快速 | 快速 | 快速 | `JIKIMAO_PEEK_MODEL` |
| 原声转写 | 快速 | 快速 | 快速 | `JIKIMAO_TRANSCRIBE_MODEL` |
| 摸头台词 | 快速 | 快速 | 快速 | `JIKIMAO_TAP_MODEL` |

| 简称 | 代理别名 |
| --- | --- |
| 快速 | `gemini-3.8-flash(low)` |
| Flash | `gemini-3.8-flash` |
| 深度低档 | `gemini-4-hydrogen(low)` |
| 深度 | `gemini-4-hydrogen` |

档位名忽略大小写和首尾空格，未知档位按 `low` 处理。非空单项环境变量优先于表格默认值。例如，仅提高追番总结档位可使用以下设置。

```powershell
$env:JIKIMAO_MODEL_PROFILE = 'low'
$env:JIKIMAO_ANIME_SUMMARY_MODEL = 'gemini-4-hydrogen(low)'
```

## 单模型

`single` 档统一使用 `JIKIMAO_SINGLE_MODEL`，忽略单项和回退变量。仅指定 `JIKIMAO_SINGLE_MODEL`、未设置档位时自动进入此档。显式设置的档位优先。

```powershell
$env:JIKIMAO_MODEL_PROFILE = 'single'
$env:JIKIMAO_SINGLE_MODEL = 'gemini-3.8-flash(low)'
```

单模型未指定别名时，优先保留同端点的自定义主模型，原本地端点仍有快速模型作为默认值。如果代理为两种接口分配不同别名，请选用前三档并单独设置 `JIKIMAO_REVIEW_SEARCH_MODEL`。

## 原版代理的前台和回退边界

- 只有前台地址与 `JIKIMAO_PROXY` 一致时才套用代理规则，默认地址为 `http://127.0.0.1:8317/v1`。比较时忽略末尾斜杠。其他地址始终使用前台配置的模型，重试也只用原模型。
- 前台表格仅自动调整原快速别名。其他主模型保留用户选择，只有显式设置对应的单项变量或单模型别名才会覆盖本次请求。配置文件和界面选择保持原值。
- 连接和首段有效文字或工具共用一个超时窗口。空分块不重置计时。连接失败、服务端错误或首段超时时最多额外请求一次，沿用本轮客户端。HTTP 4xx 不自动重试。可用 `JIKIMAO_FALLBACK_MODEL` 指定重试模型，空值表示重试原模型。
- 看番观察和追番总结分别使用 `JIKIMAO_WATCH_FALLBACK_MODEL` 和 `JIKIMAO_ANIME_FALLBACK_MODEL`。后者未设置时兼容原有观察回退设置。空值或回退与主模型相同时跳过后台切换。
- 未指定回退时，仅原本地端点的表内四种别名默认回退到快速模型。其他别名不自动切换，以免代理将内容转给不同上游。显式覆盖时请自行核对代理的上游映射。
