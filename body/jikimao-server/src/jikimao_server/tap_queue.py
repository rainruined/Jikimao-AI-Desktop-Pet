"""触摸语音的持久队列。所有更改都在服务的事件循环内同步完成。"""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from pathlib import Path

from loguru import logger

CATS = ("head1", "headN", "body1", "bodyN")
RECENT_KEEP = 15


def line_key(text):
    return re.sub(r"\W", "", unicodedata.normalize("NFKC", text))


def wav_name(sig, text, prefix="gen-", tone=None):
    if tone is not None:
        sig = f"{sig}|tone={tone}"
    # 沿用老版本的文件名，兼容已合成的语音。
    key = hashlib.sha1(f"{sig}|{text}".encode("utf-8")).hexdigest()[:20]
    return f"{prefix}{key}.wav"


def has_audio(path):
    try:
        return not path.is_symlink() and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


def _values(data, field, cat):
    groups = data.get(field) if isinstance(data, dict) else None
    values = groups.get(cat) if isinstance(groups, dict) else None
    return values if isinstance(values, list) else []


def _load_profile(data):
    queues, recent = {}, {}
    for cat in CATS:
        queues[cat] = [
            item
            for item in _values(data, "queues", cat)
            if isinstance(item, dict)
            and isinstance(item.get("sig"), str)
            and isinstance(item.get("ja"), str)
            and item["ja"].strip()
            and isinstance(item.get("wav"), str)
        ]
        recent[cat] = [
            text for text in _values(data, "recent", cat) if isinstance(text, str)
        ][-RECENT_KEEP:]
    return {"queues": queues, "recent": recent}


def _expected_name(item):
    from .jikimao_tts_prefetch import spoken_pair
    zh = item.get("zh")
    line = spoken_pair(item.get("language"), item["ja"], zh if isinstance(zh, str) else "")
    return wav_name(item["sig"], line, tone=item.get("tone")) if isinstance(line, str) and line else None


class TapQueue:
    def __init__(self, path: Path):
        self.path = path
        self.profiles = {}
        self.read_only = False
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            data = None
        if not isinstance(data, dict) or (
            not isinstance(data.get("profiles"), dict)
            and not isinstance(data.get("queues"), dict)
        ):
            logger.warning("摸头队列无法读取，保留原文件，本次仅在内存中处理。")
            self.read_only = True
            return
        profiles = data.get("profiles")
        if isinstance(profiles, dict):
            self.profiles = {key: _load_profile(p) for key, p in profiles.items()}
        else:
            # 老版没记录角色。只允许原来的极其猫接收，按音色分批迁移。
            self.profiles["legacy"] = _load_profile(data)

    def save(self):
        if self.read_only:
            return False
        tmp = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.path.parent, delete=False
            ) as f:
                tmp = Path(f.name)
                json.dump(
                    {"version": 2, "profiles": self.profiles}, f, ensure_ascii=False
                )
            os.replace(tmp, self.path)
            tmp = None
            return True
        except (OSError, UnicodeError) as exc:
            logger.warning(f"摸头队列保存失败: {exc}")
            return False
        finally:
            if tmp:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass

    def profile(self, key, sig, *, migrate=False):
        if key not in self.profiles:
            profile = self.profiles[key] = _load_profile({})
            legacy = self.profiles.get("legacy")
            if migrate and legacy:
                for cat, queue in legacy["queues"].items():
                    profile["queues"][cat] = [x for x in queue if x["sig"] == sig]
                    legacy["queues"][cat] = [x for x in queue if x["sig"] != sig]
                    profile["recent"][cat] = legacy["recent"][cat].copy()
                if not any(legacy["queues"].values()):
                    del self.profiles["legacy"]
                self.save()
        return self.profiles[key]

    def ready(self, profile, cat, sig):
        """清除缺失、重复和文件名不匹配的条目。丢弃条目时不删除文件。"""
        queue = profile["queues"][cat]
        seen = set()
        valid = []
        for item in queue:
            key = line_key(item["ja"])
            if (
                key
                and key not in seen
                and item["sig"] == sig
                and item["wav"] == _expected_name(item)
                and has_audio(self.path.parent / item["wav"])
            ):
                seen.add(key)
                valid.append(item)
        if len(valid) != len(queue):
            queue[:] = valid
            self.save()
        return queue

    def release(self, item):
        """已成功出队且音频已读入内存。仅回收没有其他引用的合成文件。"""
        name = item["wav"]
        if name != _expected_name(item):
            return
        if any(
            x["wav"] == name
            for p in self.profiles.values()
            for queue in p["queues"].values()
            for x in queue
        ):
            return
        path = self.path.parent / name
        if has_audio(path):
            try:
                path.unlink()
            except OSError:
                pass
