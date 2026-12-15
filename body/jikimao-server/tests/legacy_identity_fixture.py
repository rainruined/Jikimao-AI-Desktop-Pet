"""Synthetic names for testing the opt-in preview migration without local data."""
from unittest.mock import patch

from jikimao_server import owner_identity


LEGACY_ADDRESS = "テストさん"
LEGACY_TRANSLATION = "测试称呼"


def use_preview_address(case):
    configured = patch.multiple(owner_identity, LEGACY_ADDRESS=LEGACY_ADDRESS,
                                LEGACY_TRANSLATION=LEGACY_TRANSLATION)
    configured.start()
    case.addCleanup(configured.stop)
