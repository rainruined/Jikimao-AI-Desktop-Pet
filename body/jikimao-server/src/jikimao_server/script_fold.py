"""Comparison-only NLS conversion. Never rewrite a title or an archived message."""
import ctypes
from functools import lru_cache
import os

# Small portable fallback for non-Windows readers. The Windows app uses NLS.
_COMMON = str.maketrans(dict(pair for pair in (
    "島岛 歲岁 學学 會会 裏里 裡里 風风 國国 愛爱 時时 龍龙 書书 與与 獵猎 後后 結结 聲声 場场 "
    "觀观 貓猫 燈灯 說说 劇剧 戰战 動动 畫画 無无 們们 戲戏 轉转 傳传 點点 談谈 臺台 "
    "間间 彈弹 隊队 歸归 過过 來来 願愿 屬属 體体 門门 樹树 夢梦 號号 頭头 問问 題题 這这"
).split()))
@lru_cache(maxsize=1)
def _chinese():
    if os.name == "nt":
        try:
            fn = ctypes.WinDLL("kernel32").LCMapStringEx
            fn.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_int,
                           ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ssize_t]
            fn.restype = ctypes.c_int
            return fn
        except (AttributeError, OSError):
            pass
    return None


def fold(text: str) -> str:
    """Only for comparison. Keep the user's actual title and testimony untouched."""
    if not isinstance(text, str) or not text or text.isascii():
        return text
    convert = _chinese()
    if convert and len(text) <= 4096 and "\x00" not in text:
        # -1 counts a null-terminated UTF-16 string, including surrogate pairs.
        buf = ctypes.create_unicode_buffer(len(text) * 2 + 1)
        if convert("zh-CN", 0x02000000, text, -1, buf, len(buf), None, None, 0):
            return buf.value
    return text.translate(_COMMON)
