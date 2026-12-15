"""Only synthetic result strings. No desktop, browser, user settings or speech service."""

from types import SimpleNamespace
import unittest

from jikimao_server.desktop_controls.feedback import desktop_lines, feedback
from jikimao_server.local_reply_language import local_reply


class BrowserSpokenFeedback(unittest.TestCase):
    def check_receipt(self, zh, ja_hint, en_hint, ko_hint, *, success=False, name="browser_control"):
        command = SimpleNamespace(name=name, args={})
        ja, caption = feedback(command, {"type": "text" if success else "error", "text": zh})
        self.assertEqual(caption, zh)
        self.assertEqual(local_reply(ja, caption, "zh"), zh)
        self.assertEqual(local_reply(ja, caption, "ja"), ja)
        self.assertEqual(local_reply(ja, caption, "default"), f"{ja}\n{zh}")
        en = local_reply(ja, caption, "en")
        ko = local_reply(ja, caption, "ko")
        self.assertEqual(desktop_lines(zh), (ja, en, ko))
        self.assertIn(ja_hint, ja)
        self.assertIn(en_hint, en)
        self.assertIn(ko_hint, ko)

    def test_verified_pending_and_blocked_batch_are_distinct(self):
        self.check_receipt("已核实，当前桌面上指定的浏览器窗口已全部关闭。",
                           "全部閉じたのを確認", "windows you specified are closed", "모두 닫힌 걸 확인", success=True)
        self.check_receipt("无法确认全部浏览器窗口已关闭，请检查剩余窗口和保存提示。",
                           "全部閉じたか確認できなかった", "couldn't confirm", "모두 닫혔는지 확인하지 못")
        self.check_receipt("有浏览器窗口处于敏感状态、弹出提示或无法核实，未批量关闭。",
                           "まとめて閉じるのはやめた", "didn't close", "한꺼번에 닫지 않았")

    def test_last_page_can_be_unknown_closed_or_pending(self):
        self.check_receipt("没有能确认的上一个网页，请指定浏览器或标签页。",
                           "ブラウザーかタブ", "browser or tab", "브라우저나 탭")
        self.check_receipt("已关闭刚才打开的网页。",
                           "さっき開いたページを閉じた", "closed the page", "방금 연 페이지를 닫았", success=True)
        self.check_receipt("还不能确认网页已关闭，请检查浏览器和保存提示。",
                           "まだ確認できない", "can't yet confirm", "아직 확인할 수 없")

    def test_clarify_the_window_in_both_routes(self):
        for name in ("close_app", "browser_control"):
            with self.subTest(name=name):
                self.check_receipt("请明确要关闭的窗口。", "どのウィンドウ", "Which window", "어느 창", name=name)

    def test_named_page_and_unverified_address_have_distinct_receipts(self):
        self.check_receipt("已关闭指定网页。",
                           "指定されたページを閉じた", "closed the page you specified", "지정한 페이지를 닫았", success=True)
        self.check_receipt("无法核实目标网页的地址，请先选中该网页再试。",
                           "タブを選んで", "Select its tab", "해당 탭을 선택")

    def test_untrusted_text_appended_to_receipt_is_not_read_aloud(self):
        unexpected = "已关闭刚才打开的网页。ExampleTabTitle"
        self.assertIsNone(desktop_lines(unexpected))
        pair = feedback(SimpleNamespace(name="browser_control", args={}), {"type": "text", "text": unexpected})
        for language in ("default", "zh", "ja", "en", "ko"):
            self.assertNotIn("ExampleTabTitle", local_reply(*pair, language))
