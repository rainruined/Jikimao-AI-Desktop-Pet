"""Local-only OneBot configuration. Never write to the installed version."""
import getpass
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator

ROOT = Path(__file__).resolve().parents[1]
INSTALLED = Path(os.environ.get("JIKIMAO_INSTALLED_ROOT") or ROOT.parent / "jikimao")
CONFIG = ROOT / "qq/config.local.json"
BODY = INSTALLED / "body/jikimao-server"
sys.path[:0] = [str(ROOT / "body/jikimao-server/src"), str(ROOT / "tools")]


class QQSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")
    owner_qq: int = Field(default=0, ge=0)
    bot_qq: int = Field(default=0, ge=0)
    allowed_groups: list[int] = []
    onebot_ws_url: str = "ws://127.0.0.1:3001"
    onebot_token: str = Field(default="", repr=False)
    bot_names: list[str] = ["极其猫", "哈基米"]
    private_stranger_policy: str = "ignore"
    group_owner_chime_prob: float = Field(default=0, ge=0, le=1)
    group_random_chime_prob: float = Field(default=0, ge=0, le=1)
    voice_mode: str = Field(default="owner_command", pattern="^(off|owner_command|private_always|always)$")
    group_cooldown_sec: float = Field(default=4, ge=0, le=3600)
    group_context_size: int = Field(default=20, ge=1, le=100)
    private_context_size: int = Field(default=24, ge=1, le=100)
    chat_model: str = "gemini-3.8-flash"
    vision_model: str = "gemini-3.8-flash"
    image_model: str = "gemini-3.1-flash-image"
    share_memory_in_group: bool = False

    @field_validator("onebot_ws_url")
    @classmethod
    def local_only(cls, value):
        u = urlsplit(value)
        if (u.scheme != "ws" or u.hostname not in ("localhost", "127.0.0.1", "::1") or
                u.username is not None or u.password is not None or u.query or u.fragment or not u.port):
            raise ValueError("OneBot 仅支持显式端口的本机地址。")
        return value

    @field_validator("chat_model", "vision_model", "image_model")
    @classmethod
    def official_model(cls, value):
        # The installed proxy may use local model aliases with effort suffixes.
        if not re.fullmatch(r"gemini-[a-zA-Z0-9._-]+", value):
            raise ValueError("请配置 Gemini 模型名。")
        return value


def settings():
    if CONFIG.exists():
        return QQSettings.model_validate_json(CONFIG.read_bytes())
    path = INSTALLED / "qq/config.json"
    if not path.is_file():
        return QQSettings()
    legacy = json.loads(path.read_text("utf-8-sig"))
    for key in ("chat_model", "vision_model", "image_model", "share_memory_in_group"):
        legacy.pop(key, None)
    for key in ("owner_qq", "bot_qq"):
        legacy[key] = legacy.get(key) or 0
    return QQSettings.model_validate(legacy)


def configure():
    from jikimao_server.memory_scope import atomic_write
    try:
        data = settings().model_dump()
    except (ValueError, OSError):
        data = QQSettings().model_dump()
    for key, message in (("owner_qq", "主人 QQ 号"), ("bot_qq", "机器人小号，0 表示登录时识别"),
                         ("onebot_ws_url", "本机 OneBot WebSocket 地址"),
                         ("voice_mode", "语音 off / owner_command / private_always / always")):
        data[key] = input(f"{message}（回车保留） ").strip() or data[key]
    groups = input("群白名单，空格分隔，输入 - 清空，回车保留 ").strip()
    if groups:
        data["allowed_groups"] = [] if groups == "-" else re.split(r"[\s,，]+", groups)
    token = getpass.getpass("OneBot 令牌（输入 - 清空，回车保留） ").strip()
    if token:
        data["onebot_token"] = "" if token == "-" else token
    cfg = QQSettings.model_validate(data)
    if not cfg.owner_qq or cfg.bot_qq == cfg.owner_qq:
        raise ValueError("请填写不同的主人和小号。")
    atomic_write(CONFIG, cfg.model_dump_json(indent=2))
    print("本机配置已保存，重新启动 QQ 分身生效。")
