# 极其猫 v0.3.9 验证记录

[返回主页](../README.md) · [桌面操作](desktop-controls.md) · [安装与构建](windows.md) · [上一版记录](verification-0.3.8.md)

## 这次重点更新了什么

公开版 Windows 安装包与源码仓库现已正式内置极其猫的「常态（`StarCat_Reactions`）」与「Q 版（`jikimao`）」两套默认 Live2D 运行时立绘，安装后默认即以常态 Live2D 启动，右键菜单或立绘衣橱可随时切换形态，同时保留导入自定义 Live2D 模型的能力。工程源文件（`.psd` / `.cmo3`）继续保留在作者本机，未随公开包分发。

## Windows x64 本地验证

| 项目 | 结果 |
| --- | --- |
| 源码预检 | `tools/check_release.py` 全量扫描 685 个候选文件通过，0 项敏感或违规发现（仅放行两套默认 Live2D 运行时模型与 `model_dict.json`，继续屏蔽私有声库、密钥、本地记忆与 `.psd`/`.cmo3`）。 |
| 安装包 | 隔离目录静默解压，5,753 个文件 SHA-256 与构建清单逐一核对一致；便携 Python（73 个运行包）与本地语音/声纹自检通过。 |
| 首次使用与 Live2D | 隔离环境隐藏窗口探针通过（`status: 0`，`problems: []`）：常态 Live2D 画布渲染成功，衣橱清单确认包含 `["StarCat_Reactions", "jikimao"]` 两套默认立绘，四语言界面、跳过声纹、日历、模拟对话与完整退出（无明文凭据残留）全部通过。 |

## 验证范围与限制

本轮重点验证了双形态 Live2D 模型打包、源码导出审核、独立解压校验与隔离启动流程，未改动核心对话与桌面操控逻辑，亦未操作真实聊天账号或真实麦克风。

安装包尚未签名。请从 [v0.3.9 发布页](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/tag/v0.3.9) 下载，并按[安装指南](windows.md)核对 SHA-256。
