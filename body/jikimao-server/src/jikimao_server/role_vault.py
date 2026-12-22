"""Opt-in DPAPI protection for a single role and API root, without storage I/O."""
from base64 import b64decode, b64encode
from hashlib import sha256
from urllib.parse import urlsplit

from .memory_scope import validate_role
from .model_policy import normalize_endpoint

try:
    import win32crypt
    from win32cryptcon import CRYPTPROTECT_UI_FORBIDDEN
except (ImportError, OSError):
    win32crypt = None


_PREFIX = "dpapi1:"
_MAX_BLOB = 16384
_ERROR = "无法使用当前 Windows 用户保护或读取此角色的密钥。"


def available() -> bool:
    return win32crypt is not None


def _entropy(role_id: str, endpoint: str) -> bytes:
    uid = validate_role(role_id)
    if not isinstance(endpoint, str) or len(endpoint) > 2048 or not endpoint.isprintable():
        raise ValueError
    root = normalize_endpoint(endpoint)
    if not root or urlsplit(root).port == 8317:
        raise ValueError
    return sha256(f"jikimao:role-key:v1\0{uid}\0{root}".encode()).digest()


def _key(key: str) -> str:
    if (not isinstance(key, str) or not 1 <= len(key) <= 8192 or not key.isascii()
            or not key.isprintable() or " " in key):
        raise ValueError
    return key


def seal(key: str, role_id: str, endpoint: str) -> str:
    """Use the current Windows user only. Never prompt or fall back to plaintext."""
    try:
        if win32crypt is not None:
            payload = win32crypt.CryptProtectData(
                _key(key).encode("ascii"), None, _entropy(role_id, endpoint),
                None, None, CRYPTPROTECT_UI_FORBIDDEN,
            )
            blob = _PREFIX + b64encode(payload).decode("ascii")
            if payload and len(blob) <= _MAX_BLOB:
                return blob
    except Exception:
        # Discard native and decoding errors, including their exception context.
        pass
    raise ValueError(_ERROR)


def unseal(blob: str, role_id: str, endpoint: str) -> str:
    """Require a canonical envelope and matching account, role and API root."""
    try:
        if (win32crypt is not None and isinstance(blob, str)
                and len(blob) <= _MAX_BLOB and blob.startswith(_PREFIX)):
            encoded = blob[len(_PREFIX):]
            payload = b64decode(encoded, validate=True)
            if payload and b64encode(payload).decode("ascii") == encoded:
                _, raw = win32crypt.CryptUnprotectData(
                    payload, _entropy(role_id, endpoint), None, None, CRYPTPROTECT_UI_FORBIDDEN,
                )
                return _key(raw.decode("ascii"))
    except Exception:
        pass
    raise ValueError(_ERROR)
