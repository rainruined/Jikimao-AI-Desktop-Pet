"""Synthetic accessibility trees only. No desktop, browser, network or COM access."""
from contextlib import nullcontext
from dataclasses import replace
from itertools import count
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from jikimao_server.desktop_controls import browser_video as video, windows_uia
from jikimao_server.desktop_controls.policy import Refused, Window


_PAGE = "https://www.bilibili.com/"
_FIRST = _PAGE + "video/BV1xx411c7mD"
_SECOND = _PAGE + "video/av234567"
_THIRD = _PAGE + "bangumi/play/ep123"
_YT = "https://www.youtube.com"
_NICO = "https://www.nicovideo.jp"
_BOUNDS = (0, 0, 1000, 700)


class Node:
    """Mock the narrow Windows UIA interface, including stale/replaced elements."""
    serial = count(1)

    def __init__(self, kind, parent=None, *, value="", rect=_BOUNDS, **kw):
        self.kind, self.value, self.rect = kind, value, rect
        self.runtime_id = (42, next(self.serial))
        self.pid = 100 if parent is None else 200  # Chromium renderer != browser process.
        self.name = self.class_name = self.automation_id = ""
        self.enabled = self.invokable = True
        self.password = self.offscreen = False
        self.invoke = Mock()
        self._parent, self.items = parent, []
        vars(self).update(kw)
        if parent:
            parent.items.append(self)

    def parent(self):
        return self._parent

    def find_all(self, kind, limit=512, *, visible=False):
        results = []
        for child in self.items:
            if child.kind == kind and (not visible or not child.offscreen):
                results.append(child)
            results.extend(child.find_all(kind, limit, visible=visible))
        if len(results) > limit:
            raise Refused("Too many elements")
        return results

    def link(self, value, x=30, y=110, width=240, height=112, **kw):
        return Node(50005, self, value=value, rect=(x, y, x + width, y + height), **kw)


class VideoTests(unittest.TestCase):
    def setUp(self):
        self.window = Window(10, 100, "70", r"D:\Fixture\chrome.exe", "Fictional title",
                             "Chrome_WidgetWin_1", 30, "Renderer", _BOUNDS, (1024, 768), False)
        self.root = Node(50032, hwnd=self.window.hwnd)
        self.doc = Node(50030, self.root, value=_PAGE, rect=(10, 80, 980, 680))
        self.device = Mock()
        self.device.current.return_value = self.window
        self.device.visible.return_value = True
        harness = patch.object(video, "automation", return_value=nullcontext(self.root))
        self.automation = harness.start()
        self.addCleanup(harness.stop)

    def open(self, number=1, *, site="", guard=lambda: True):
        return video.open_video(self.device, self.window, number, site=site, guard=guard)

    def test_domains_only_from_https_authority(self):
        for site, addr in (("bilibili", "https://search.bilibili.com/all?keyword=sample"),
                           ("youtube", "HTTPS://M.YOUTUBE.COM:443/"),
                           ("niconico", _NICO + "/ranking")):
            self.assertEqual(video.site_of(addr), site)
        for value in (None, "", "YouTube", "http://www.youtube.com", "file:///video",
                      "https://attacker.example/?next=www.youtube.com",
                      "https://youtube.com.attacker.example", "https://user@www.youtube.com/",
                      "https://www.youtube.com:444/", "https://www.youtube.com\\@example.org",
                      "https://www.youtube.com/\n", "https://[", "x" * 5000):
            with self.subTest(url=str(value)[:64]):
                self.assertEqual(video.site_of(value), "")

    def test_visual_rows_before_dom_order_and_deduplication(self):
        third = self.doc.link(_THIRD, 20, 312, name="fictional third")
        title = self.doc.link(_FIRST + "/?spm_id_from=fixture", 25, 235, height=26)
        right = self.doc.link(_SECOND, 345, 101)
        left = self.doc.link(_FIRST, 20, 106)
        self.assertEqual(self.open(2), "已请求打开当前网页的第 2 个视频。")
        right.invoke.assert_called_once_with()
        for node in (third, title, left):
            node.invoke.assert_not_called()
        self.open(3)
        third.invoke.assert_called_once_with()
        with self.assertRaisesRegex(Refused, "只有 3 个视频，无法打开第 4 个"):
            self.open(4)

    def test_youtube_watch_shorts_live_are_deduplicated_by_id(self):
        self.doc.value = _YT + "/feed/subscriptions"
        one = self.doc.link("/watch?list=example&v=ABC_-012345&t=10")
        dup = self.doc.link(_YT + "/shorts/ABC_-012345", 30, 245)
        live = self.doc.link("//www.youtube.com/live/abC_-012345?feature=share", 350)
        self.open(2, site="youtube")
        live.invoke.assert_called_once_with()
        one.invoke.assert_not_called()
        dup.invoke.assert_not_called()
        with self.assertRaisesRegex(Refused, "只有 2 个视频"):
            self.open(3)

    def test_duplicate_title_cannot_start_a_row(self):
        self.doc.link(_FIRST, 25, 80)
        self.doc.link(_FIRST, 25, 220, height=20)
        right = self.doc.link(_SECOND, 380, 225)
        left = self.doc.link(_THIRD, 25, 228)
        self.open(2)
        left.invoke.assert_called_once_with()
        right.invoke.assert_not_called()

    def test_niconico_and_firefox(self):
        self.doc.value = _NICO + "/ranking"
        self.window = replace(self.window, kind="MozillaWindowClass", path=r"D:\Fixture\firefox.exe")
        self.device.current.return_value = self.window
        nico = self.doc.link("/watch/sm12345678")
        self.open(1, site="niconico")
        nico.invoke.assert_called_once_with()

    def test_excludes_promotions_including_duplicate_thumbnail_and_title(self):
        promoted = Node(50026, self.doc, class_name="video-card is-ad-slot")
        skipped = [
            promoted.link(_FIRST), self.doc.link(_FIRST + "/?source=homepage"),
            self.doc.link(_SECOND, name="Sponsored · example"),
            self.doc.link(_PAGE + "video/av100", name="推广"),
            self.doc.link(_PAGE + "video/av101", automation_id="sponsored-content"),
            self.doc.link(_PAGE + "video/av102?ad_id=456"),
            self.doc.link(_PAGE + "video/av103", name="広告"),
            self.doc.link(_PAGE + "video/av104", name="광고"),
        ]
        useful = self.doc.link(_THIRD, 25, 270, name="Adventure on the coast")
        self.open()
        useful.invoke.assert_called_once_with()
        for node in skipped:
            node.invoke.assert_not_called()

    def test_excludes_hidden_disabled_password_and_non_invokable(self):
        for kw in ({"offscreen": True}, {"invokable": False}, {"enabled": False},
                   {"password": True}, {"width": 2}, {"y": 800}, {"y": 5, "height": 22},
                   {"x": 1200}, {"width": float("nan")}):
            self.doc.link(_FIRST, **kw)
        Node(50000, self.doc, value=_FIRST)  # button, not a hyperlink
        Node(50026, self.doc, offscreen=True).link(_FIRST)
        valid = self.doc.link(_SECOND, 90, 200)
        self.open()
        valid.invoke.assert_called_once_with()

    def test_unsafe_or_unrelated_links_never_invoked(self):
        candidates = (
            "javascript:example", "file:///C:/media", "https://example.org/video/av123",
            _PAGE + "video/av123/more", _PAGE + "video/BV123", _PAGE + "video/av0",
            _PAGE + "video/av123?redirect=https://example.org", _PAGE + "redirect?url=" + _FIRST,
            _PAGE + "video/av123\\stuff", _PAGE + "video/av123\n",
            "https://cm.bilibili.com/video/av123", _YT + "/watch?v=ABC_-012345",
            "https://www.bilibili.com@evil.example/video/av123", "video/av123", "///video/av123", "",
        )
        for url in candidates:
            self.assertIsNone(video._video_key(_PAGE, url))
        for path in ("/watch?v=short", "/watch?v=ABC_-012345&v=ABC_-012345",
                     "/watch?url=redirect&v=ABC_-012345", "/shorts/../watch", "/channel/ABC_-012345"):
            self.assertIsNone(video._video_key(_YT, path))
        with self.assertRaisesRegex(Refused, "没有可确认"):
            self.open()

    def test_unrelated_document_and_popup_links(self):
        embedded = Node(50030, self.doc, value=_PAGE, rect=(20, 90, 310, 210))
        child = embedded.link(_FIRST)
        toolbar = self.root.link(_SECOND)
        valid = self.doc.link(_THIRD, 350)
        self.open()
        valid.invoke.assert_called_once_with()
        child.invoke.assert_not_called()
        toolbar.invoke.assert_not_called()
        Node(50030, self.root, value=_PAGE)
        with self.assertRaisesRegex(Refused, "暂时读不到"):
            self.open()

    def test_reject_unsupported_page_and_wrong_requested_site(self):
        item = self.doc.link(_FIRST)
        with self.assertRaisesRegex(Refused, "不符"):
            self.open(site="youtube")
        for value in ("", "https://example.org", "https://www.bilibili.com.attacker.example",
                      _YT + "/feed/history", _PAGE + "account", _NICO + "/my/history"):
            self.doc.value = value
            with self.assertRaisesRegex(Refused, "视频列表"):
                self.open()
        item.invoke.assert_not_called()

    def test_invalid_requests_and_wrong_window_rejected_before_automation(self):
        for number in (True, 0, -1, 1.1, "1", None, 51):
            with self.assertRaises(Refused):
                self.open(number)
        with self.assertRaises(Refused):
            self.open(site="arbitrary")
        self.device.current.return_value = replace(self.window, pid=120)
        with self.assertRaises(Refused):
            self.open()
        for args in ({"path": r"D:\Fixture\notepad.exe"}, {"kind": "FakeBrowser"}, {"protected": True}):
            candidate = replace(self.window, **args)
            self.device.current.return_value = candidate
            with self.assertRaises(Refused):
                video.open_video(self.device, candidate, 1, guard=lambda: True)
        self.automation.assert_not_called()

    def test_recheck_stale_address_changed_order_new_runtime_and_moved_link(self):
        for change in ("url", "new-first", "runtime", "position", "pid", "link", "parameters"):
            with self.subTest(change=change):
                self.root.items.clear()
                doc = Node(50030, self.root, value=_PAGE)
                card = doc.link(_FIRST, 400)
                def second_read():
                    if change == "url":
                        doc.value += "?page=2"
                    elif change == "new-first":
                        doc.link(_SECOND, 50)
                    elif change == "runtime":
                        card.runtime_id = (0, 100)
                    elif change == "pid":
                        card.pid += 1
                    elif change == "position":
                        card.rect = (200, 120, 420, 230)
                    elif change == "link":
                        card.value = _THIRD
                    elif change == "parameters":
                        card.value += "?p=3"
                    return self.window
                self.device.current.reset_mock()
                self.device.current.side_effect = lambda: self.window if self.device.current.call_count == 1 else second_read()
                with self.assertRaisesRegex(Refused, "已变化"):
                    self.open()
                card.invoke.assert_not_called()

    def test_popup_obscures_video_or_link_geometry_is_ambiguous(self):
        first = self.doc.link(_FIRST)
        self.device.visible.return_value = False
        with self.assertRaisesRegex(Refused, "已变化"):
            self.open()
        self.device.visible.assert_called_once_with(self.window, (150, 166))
        self.device.visible.return_value = True
        second = self.doc.link(_SECOND)
        with self.assertRaisesRegex(Refused, "读不到"):
            self.open()
        first.invoke.assert_not_called()
        second.invoke.assert_not_called()

    def test_final_guard_and_foreground_change_cancel_without_invocation(self):
        card = self.doc.link(_FIRST)
        self.device.current.side_effect = [self.window, self.window, replace(self.window, focus=90)]
        with self.assertRaisesRegex(Refused, "浏览器窗口"):
            self.open()
        self.device.current.side_effect = None
        self.device.current.reset_mock()
        with self.assertRaisesRegex(Refused, "权限已变化"):
            self.open(guard=lambda: self.device.current.call_count < 3)
        with patch.object(video, "monotonic", side_effect=[1, 9]):
            with self.assertRaisesRegex(Refused, "读不到"):
                self.open()
        card.invoke.assert_not_called()

    def test_card_reused_during_final_foreground_check_is_not_invoked(self):
        for field, changed in (("value", _SECOND), ("runtime_id", (42, -1)), ("offscreen", True)):
            with self.subTest(field=field):
                self.doc.items.clear()
                card = self.doc.link(_FIRST)
                self.device.visible.reset_mock()

                def current():
                    if self.device.visible.called:
                        setattr(card, field, changed)
                    return self.window

                self.device.current.side_effect = current
                with self.assertRaisesRegex(Refused, "已变化"):
                    self.open()
                card.invoke.assert_not_called()

    def test_invocation_failure_never_retries(self):
        card = self.doc.link(_FIRST)
        card.invoke.side_effect = Refused("Invocation failed")
        with self.assertRaises(Refused):
            self.open()
        card.invoke.assert_called_once_with()

    def test_uia_adapter_uses_legacy_link_value_and_only_the_invoke_pattern(self):
        # Exercise the production UIA property IDs and COM wrapper, with
        # in-memory stand-ins for all provider objects and no COM apartment.
        def element(kind, index, parent=None, url=""):
            return SimpleNamespace(
                parent=parent, CurrentControlType=kind, CurrentProcessId=100 if parent is None else 200,
                CurrentIsOffscreen=False, CurrentIsEnabled=True, CurrentIsPassword=False,
                CurrentBoundingRectangle=SimpleNamespace(left=10, top=80, right=490, bottom=310),
                CurrentClassName="item", CurrentAutomationId="", CurrentName="fixture",
                GetRuntimeId=lambda: (42, index), FindAll=Mock(),
                GetCurrentPropertyValue=Mock(side_effect={30031: True, 30045: "", 30093: url}.get),
                GetCurrentPattern=Mock(),
            )

        root = element(50032, 1)
        doc = element(50030, 2, root, _PAGE)
        link = element(50005, 3, doc, _FIRST)
        root.FindAll.return_value = SimpleNamespace(Length=1, GetElement=lambda i: doc)
        doc.FindAll.return_value = SimpleNamespace(Length=1, GetElement=lambda i: link)
        session = SimpleNamespace(
            active=True, guard=lambda: True, root_id=root.GetRuntimeId(), api=Mock(), nodes=set(),
            walker=SimpleNamespace(GetParentElement=lambda node: node.parent),
            types=SimpleNamespace(IUIAutomationInvokePattern=object()),
        )
        self.automation.return_value = nullcontext(windows_uia.Node(session, root))
        self.open()
        session.api.CreatePropertyCondition.assert_any_call(30003, 50030)
        session.api.CreatePropertyCondition.assert_any_call(30003, 50005)
        session.api.CreatePropertyCondition.assert_any_call(30022, False)
        link.GetCurrentPropertyValue.assert_any_call(30093)
        link.GetCurrentPattern.assert_called_once_with(10000)
        link.GetCurrentPattern.return_value.QueryInterface.return_value.Invoke.assert_called_once_with()
        root.GetCurrentPropertyValue.assert_not_called()
        doc.GetCurrentPattern.assert_not_called()
