"""Synthetic keyboard receipts. No settings, input devices or network."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from jikimao_server.desktop_controls.feedback import desktop_lines, feedback
from jikimao_server.local_reply_language import local_reply


_DISABLED = "键盘控制已在设置中关闭，这次没有输入。请在「联网与桌面工具」中开启「文字输入和快捷键」，并保存工具权限。"
_CLARIFY = "请说清要输入的原文和目标窗口，这次没有输入。"
_WAITING = "要输入到哪里？请在一分钟内告诉我目标窗口，我只会填入文字，不会发送。"
_WEB_FIELD = "请先点一下要输入的网页文本框，地址栏、密码框和搜索栏不能代填。"
_OCCUPIED = "网页输入框已有内容，未覆盖或发送。"
_UNVERIFIED = "没能确认网页中的文字，请核对输入框，未发送。"
_QQ_TYPED = "已填入当前 QQ 聊天框，没有发送。"
_QQ_EMPTY = "请先打开一个 QQ 聊天窗口，确认输入框为空。这次没有发送。"


class KeyboardReceipt(unittest.TestCase):
    def receipt(self, zh, *, success=False, name="type_text"):
        command = SimpleNamespace(name=name, args={"text": "FixtureDraft", "window_title": "FixtureWindow"})
        pair = feedback(command, {"type": "text" if success else "error", "text": zh})
        rendered = {language: local_reply(*pair, language) for language in ("zh", "ja", "en", "ko", "default")}
        self.assertEqual(rendered["zh"], zh)
        self.assertEqual(rendered["default"], rendered["ja"] + "\n" + zh)
        self.assertEqual(desktop_lines(zh), (rendered["ja"], rendered["en"], rendered["ko"]))
        for text in rendered.values():
            self.assertNotIn("Fixture", text)
        return rendered

    def test_recent_app_and_text_box_receipts_in_both_routes(self):
        for zh, success, ja, en, ko in (
            ("已关闭刚才打开的应用窗口。", True,
             "アプリのウィンドウを閉じた", "closed the app window", "앱 창을 닫았"),
            ("无法确认刚才打开的应用窗口，请直接说出应用名称。", False,
             "アプリの名前", "name of the app", "앱 이름"),
            ("还不能确认应用窗口已关闭，请检查保存提示或系统托盘。", False,
             "保存の確認画面やシステムトレイ", "save prompt or look in the system tray", "저장 안내나 시스템 트레이"),
            ("输入框内已有内容，未覆盖。", False,
             "上書きしてない", "didn't overwrite", "덮어쓰지 않았"),
            ("没有核实输入结果，请先检查目标输入框。", False,
             "確認できなかった", "couldn't verify", "확인하지 못"),
        ):
            for route in ("browser_control", "type_text"):
                with self.subTest(route=route, zh=zh):
                    lines = self.receipt(zh, success=success, name=route)
                    for language, hint in (("ja", ja), ("en", en), ("ko", ko)):
                        self.assertIn(hint, lines[language])

    def test_disabled_names_the_controls_to_enable_and_save(self):
        lines = self.receipt(_DISABLED)
        for language, labels in {
            "zh": ("没有输入", "联网与桌面工具", "文字输入和快捷键", "保存工具权限"),
            "ja": ("入力してない", "ウェブとデスクトップのツール", "文字入力とショートカット", "ツールの権限を保存"),
            "en": ("didn't type", "Web and desktop tools", "Typing and keyboard shortcuts", "Save tool permissions"),
            "ko": ("입력하지 않았", "웹 및 데스크톱 도구", "텍스트 입력 및 단축키", "도구 권한 저장"),
        }.items():
            for label in labels:
                self.assertIn(label, lines[language])

    def test_clarification_and_one_minute_draft_are_distinct(self):
        unclear, pending = self.receipt(_CLARIFY), self.receipt(_WAITING)
        for language, exact, timeout, no_send in (
            ("zh", "原文", "一分钟", "不会发送"),
            ("ja", "そのまま", "1分以内", "送信はしない"),
            ("en", "exact text", "next minute", "without sending"),
            ("ko", "그대로", "1분 안에", "전송하지 않을"),
        ):
            self.assertIn(exact, unclear[language])
            self.assertNotIn(timeout, unclear[language])
            self.assertIn(timeout, pending[language])
            self.assertIn(no_send, pending[language])

    def test_web_input_exclusions_and_no_send_receipts(self):
        field, occupied, unverified = map(self.receipt, (_WEB_FIELD, _OCCUPIED, _UNVERIFIED))
        for language, exclusions, draft, check in (
            ("zh", ("地址栏", "密码框", "搜索栏"), "未覆盖或发送", "未发送"),
            ("ja", ("アドレスバー", "パスワード欄", "検索欄"), "上書きも送信もしてない", "送信はしてない"),
            ("en", ("address bar", "password fields", "search boxes"), "didn't overwrite or send", "didn't send"),
            ("ko", ("주소 표시줄", "비밀번호 입력란", "검색창"), "덮어쓰거나 전송하지 않았", "전송하지 않았"),
        ):
            for label in exclusions:
                self.assertIn(label, field[language])
            self.assertIn(draft, occupied[language])
            self.assertIn(check, unverified[language])

    def test_qq_draft_and_empty_box_request_both_confirm_no_send(self):
        typed, empty = self.receipt(_QQ_TYPED, success=True), self.receipt(_QQ_EMPTY)
        for language, drafted, no_send, prompt, stopped in (
            ("zh", "已填入", "没有发送", "输入框为空", "没有发送"),
            ("ja", "入力した", "送信はしてない", "入力欄が空", "送信してない"),
            ("en", "typed the text", "without sending", "message box is empty", "didn't send"),
            ("ko", "입력만", "전송하지 않았", "입력란이 비어", "전송하지 않았"),
        ):
            for label in ("QQ", drafted, no_send):
                self.assertIn(label, typed[language])
            for label in ("QQ", prompt, stopped):
                self.assertIn(label, empty[language])

    def test_receipts_with_extra_diagnostics_are_not_repeated(self):
        for text in (_DISABLED, _WAITING, _UNVERIFIED, _QQ_TYPED, _QQ_EMPTY):
            unexpected = text + "FixtureDraft"
            self.assertIsNone(desktop_lines(unexpected))
            pair = feedback(SimpleNamespace(name="type_text", args={}), {"type": "error", "text": unexpected})
            for language in ("zh", "ja", "en", "ko", "default"):
                self.assertNotIn("FixtureDraft", local_reply(*pair, language))


class KeyboardPromptRoute(unittest.IsolatedAsyncioTestCase):
    def test_missing_window_result_preserves_the_time_limit(self):
        from jikimao_server import companion_tools as tools

        item = tools._result(tools._KEYBOARD_TARGET, error=True)["content_items"][0]
        ja, zh = feedback(SimpleNamespace(name="type_text", args={}), item)
        self.assertEqual(zh, _WAITING)
        self.assertEqual(ja, desktop_lines(_WAITING)[0])

    async def test_keyboard_request_uses_the_localized_prompt_before_dispatch(self):
        from jikimao_server import companion_tools as tools

        for enabled, expected in ((False, _DISABLED), (True, _CLARIFY)):
            turn = SimpleNamespace(
                names=set(), used=set(), choice=None, typing_prompt=tools._KEYBOARD_CLARIFY,
                keyboard_request=None, keyboard_grant=tools.policy.keyboard_grant(), typing_draft=None,
            )
            with (self.subTest(enabled=enabled),
                  patch.object(tools, "_owner_memory_turn", return_value=turn),
                  patch.object(tools.policy, "allowed", return_value=enabled),
                  patch.object(tools, "invoke") as invoke):
                ja, zh = await tools.direct_local_action(object())
                self.assertEqual(zh, expected)
                self.assertEqual(desktop_lines(zh), (ja, local_reply(ja, zh, "en"), local_reply(ja, zh, "ko")))
                invoke.assert_not_called()
