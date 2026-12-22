"""Synthetic local keys only. No credential store, settings file or network."""
from unittest import TestCase, skipUnless
from unittest.mock import patch

from jikimao_server import role_vault as vault

ROLE = "role_测试"
ENDPOINT = "https://api.example.invalid/v1"
KEY = "synthetic-role-secret"


class RoleVaultTests(TestCase):
    def test_missing_provider_has_no_plaintext_fallback(self):
        with patch.object(vault, "win32crypt", None):
            self.assertFalse(vault.available())
            for func in (vault.seal, vault.unseal):
                with self.assertRaises(ValueError):
                    func(KEY, ROLE, ENDPOINT)

    def test_invalid_input_is_rejected_before_dpapi(self):
        with patch.object(vault, "win32crypt") as native:
            for raw in ("", " ", "\x00", KEY + "\n", "a b", "隐藏", "x" * 8193, None):
                with self.assertRaises(ValueError):
                    vault.seal(raw, ROLE, ENDPOINT)
            for role, root in (("", ENDPOINT), ("..", ENDPOINT), ("a" * 121, ENDPOINT),
                               (ROLE, ""), (ROLE, ENDPOINT + "?key=x"), (ROLE, "http://127.0.0.1:8317/v1"),
                               (ROLE, ENDPOINT + "a" * 2048), (ROLE, "file:///tmp")):
                with self.assertRaises(ValueError):
                    vault.seal(KEY, role, root)
                with self.assertRaises(ValueError):
                    vault.unseal("dpapi1:YWJj", role, root)
            for raw in (KEY, None, "", "dpapi1:", "dpapi1:AAAA!", "dpapi2:YWJj", "dpapi1:" + "A" * 16384):
                with self.assertRaises(ValueError):
                    vault.unseal(raw, ROLE, ENDPOINT)
            native.CryptProtectData.assert_not_called()
            native.CryptUnprotectData.assert_not_called()

    def test_native_errors_do_not_escape(self):
        with patch.object(vault, "win32crypt") as native, patch.object(
            vault, "CRYPTPROTECT_UI_FORBIDDEN", 1, create=True,
        ):
            native.CryptProtectData.side_effect = OSError(KEY)
            native.CryptUnprotectData.side_effect = OSError(KEY)
            for func, data in ((vault.seal, KEY), (vault.unseal, "dpapi1:YWJj")):
                with self.assertRaises(ValueError) as failure:
                    func(data, ROLE, ENDPOINT)
                self.assertIsNone(failure.exception.__context__)
                self.assertNotIn(KEY, str(failure.exception))
            self.assertEqual(native.CryptProtectData.call_args.args[-1], 1)
            self.assertEqual(native.CryptUnprotectData.call_args.args[-1], 1)

    @skipUnless(vault.available(), "Windows DPAPI required")
    def test_dpapi_round_trip_and_isolation(self):
        blob = vault.seal(KEY, ROLE, ENDPOINT)
        self.assertNotIn(KEY, blob)
        self.assertNotEqual(blob, vault.seal(KEY, ROLE, ENDPOINT))
        self.assertEqual(vault.unseal(blob, ROLE, ENDPOINT + "/"), KEY)
        for role, root in (("another", ENDPOINT), (ROLE, "https://other.example.invalid/v1"),
                           (ROLE, ENDPOINT + "/v2"), (ROLE, ENDPOINT.replace("https:", "http:"))):
            with self.assertRaises(ValueError):
                vault.unseal(blob, role, root)
        with self.assertRaises(ValueError):
            vault.unseal(blob[:-8] + "AAAAAAAA", ROLE, ENDPOINT)

    @skipUnless(vault.available(), "Windows DPAPI required")
    def test_local_endpoint_and_max_key_size(self):
        root = "http://127.0.0.1:11434/v1"
        key = "x" * 8192
        blob = vault.seal(key, ROLE, root)
        self.assertEqual(vault.unseal(blob, ROLE, root), key)
        with self.assertRaises(ValueError):
            vault.unseal(blob, ROLE, root.replace("11434", "11435"))
