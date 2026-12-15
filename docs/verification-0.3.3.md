# 极其猫 0.3.3 验收记录

[返回主页](../README.md) · [Windows 使用与构建](windows.md) · [上一个版本](verification-0.3.2.md)

在一台 Windows x64 电脑上从公开源码清单构建，1,033 项 Python 测试、137 项前端 Node 测试和 TypeScript 类型检查通过。

## DeepSeek 的兼容范围

验证使用真实的配置接口与 OpenAI Python SDK，网络层用内存中的模拟响应替代。没有连接线上 DeepSeek 或使用真实密钥。示例模型名取自 [DeepSeek 接入指南](https://api-docs.deepseek.com/zh-cn/)。

| 场景 | 实际核对的内容 |
| --- | --- |
| 文字与语音 | 官方根地址和带 `/v1` 的地址均能正确生成请求。保留所选模型和本机语音转写，能读取分段返回的正文。 |
| 切换服务 | 上一服务准备的混合消息含有音频时，新请求保留文字与图像，不再带上原始音频。原消息保持不变。 |
| 工具续答 | 模拟模型调用工具、工具返回结果和模型继续作答。按[官方工具调用示例](https://api-docs.deepseek.com/zh-cn/guides/tool_calls/)对携带工具的请求关闭思考模式。无工具的普通对话不额外指定思考模式。 |
| 屏幕共享 | 模拟陪看请求保留图像，移除桌面音轨。不会把原声提交给 DeepSeek 聊天接口做二次转写。线上可用性取决于所选模型是否[支持图片输入](https://api-docs.deepseek.com/zh-cn/guides/vision/)。 |
| 其他服务 | 检查 Gemini 仍能附带原声，自定义路径和相似域名不会误用针对 DeepSeek 官方地址的选项。 |

[查看五项兼容性测试](../body/jikimao-server/tests/test_deepseek_compatibility.py)。测试用的工具只返回固定文本。测试没有验证云端模型的回答质量、响应速度、可用额度或联网工具效果。

## 安装与文档

- 安装包解压后核对 5,610 个文件，逐个比较摘要。安装器与启动器的七档图标和源 ICO 一致。
- 在临时目录启动隔离测试，检查本机语音服务、首开向导、默认称呼、CLIProxy 风险确认、日记和两轮记忆问答。未采集真实麦克风或桌面画面。
- 逐一检查四语 README 的页内导航和相对路径。下载页在 320、390、768、880、1260、1440 六种目标窗口宽度下均无水平滚动，主标题保持两行。
- 四语说明和安装包的 `notices/README.txt` 均已注明 [ZipZipPipe](https://space.bilibili.com/4168597) 的 Gemini 猫娘原画及[原作者的使用要求](https://www.pixiv.net/artworks/148186519)。安装包不含个人 Live2D 模型文件和 Cubism Core 运行库。

安装包未签名。公开源码按文件清单和图片摘要导出，常见凭证与本机路径扫描没有报告问题。发布前仍需核对素材、图标与第三方组件的分发权限。
