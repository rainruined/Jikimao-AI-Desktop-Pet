# -*- coding: utf-8 -*-
"""VOICEVOX 读音修正：合成前把容易读错的词换成假名。

规则表在 应用目录/读音修正.txt（用户可编辑，按修改时间缓存，改完下一句就生效）。
只影响送给 VOICEVOX 的文字，气泡 / 字幕里显示的原文不变。
"""
import os
import re
from pathlib import Path

from loguru import logger

RULE_FILE = Path(
    os.environ.get(
        "JIKIMAO_READING_FIX",
        str(Path(__file__).resolve().parents[5] / "读音修正.txt"),
    )
)

_cache = {"key": None, "plain": [], "regex": []}


def _load():
    try:
        st = RULE_FILE.stat()
        key = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        _cache.update(key=None, plain=[], regex=[])
        return
    if _cache["key"] == key:
        return
    plain, regex = [], []
    for n, raw in enumerate(RULE_FILE.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        src, dst = line.rsplit("=", 1)
        src, dst = src.strip(), dst.strip()
        if src.startswith("re:"):
            try:
                regex.append((re.compile(src[3:]), dst))
            except re.error as e:
                logger.warning(f"读音修正.txt 第 {n} 行正则写错了，已跳过: {e}")
        elif src:
            plain.append((src, dst))
    plain.sort(key=lambda p: len(p[0]), reverse=True)  # 长的优先，避免「他の」抢掉「他のもの」之类的长规则
    _cache.update(key=key, plain=plain, regex=regex)


def apply(text: str) -> str:
    """返回送给 VOICEVOX 的文字。规则文件有问题时原样返回，不影响出声。"""
    if not text:
        return text
    try:
        _load()
        out = text
        if _cache["plain"]:
            pattern = "|".join(re.escape(s) for s, _ in _cache["plain"])
            table = dict(_cache["plain"])
            out = re.sub(pattern, lambda m: table[m.group(0)], out)
        for rx, dst in _cache["regex"]:
            out = rx.sub(dst, out)
        return out
    except Exception as e:  # noqa: BLE001
        logger.warning(f"读音修正失败（按原文合成）: {e}")
        return text
