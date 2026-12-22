"""Synthetic receipts only. No browser, model, desktop device, or running server."""

import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from jikimao_server import companion_open, companion_tools, time_answer
from jikimao_server.desktop_controls.feedback import feedback, launch_receipt
from jikimao_server.local_reply_language import local_reply


def localized(pair):
    return tuple(local_reply(*pair, lang) for lang in ("en", "ko"))


def desktop(name, text, *, failed=False, **args):
    command = SimpleNamespace(name=name, args=args)
    item = {"type": "error" if failed else "text", "text": text}
    return localized(feedback(command, item))


class LocalReplies(unittest.TestCase):
    def test_unknown_is_neutral_and_does_not_repeat_diagnostics(self):
        ja, zh = "未知の返事", r"未知 C:\fixture\private.txt"
        en, ko = localized((ja, zh))
        self.assertIn("check", en)
        self.assertIn("확인", ko)
        for value in (en, ko):
            self.assertNotIn("private", value)
        self.assertEqual(local_reply(ja, zh, "ja"), ja)
        self.assertEqual(local_reply(ja, zh, "zh"), zh)
        self.assertEqual(local_reply(ja, zh, "default"), ja + "\n" + zh)

    def test_verified_and_unverified_are_distinct(self):
        verified = desktop("open_local_path", "已核对文件夹窗口。")
        pending = desktop("open_local_path", "已请求打开文件夹，未确认文件夹窗口。")
        self.assertIn("is open", verified[0])
        self.assertIn("열렸어요", verified[1])
        self.assertIn("haven't seen", pending[0])
        self.assertIn("확인하지 못", pending[1])
        self.assertIn("behind", localized(launch_receipt(1, visible=True).reply)[0])
        self.assertIn("can't tell", localized(launch_receipt(1).reply)[0])
        app = desktop("open_app", "已请求启动应用「Example」。")
        self.assertIn("asked", app[0])
        self.assertIn("요청", app[1])
        missing = desktop("open_app", "没有找到可直接启动的同名应用。", failed=True)
        self.assertIn("couldn't find", missing[0])
        self.assertIn("찾지 못", missing[1])

    def test_window_and_key_receipts_report_only_the_observed_event(self):
        closed = desktop("close_app", "已请求关闭该窗口，请留意保存提示。")
        self.assertIn("save prompt", closed[0])
        self.assertIn("요청", closed[1])
        typed = desktop("type_text", "已输入文字，未按发送键。")
        self.assertIn("without sending", typed[0])
        self.assertIn("누르지 않았", typed[1])
        sent = desktop("type_text", "已输入文字并按下指定发送键，请在目标窗口核对。")
        self.assertIn("pressed", sent[0])
        self.assertIn("확인", sent[1])
        self.assertNotIn("delivered", sent[0])
        partial = desktop("type_text", "可能已输入部分文字，后续操作已停止，请先核对窗口。", failed=True)
        self.assertIn("partial", partial[0])
        self.assertIn("일부", partial[1])

    def test_player_actions_and_counts_are_requests_not_proof_of_completion(self):
        for action, label in (("play", "继续播放"), ("pause", "暂停"), ("play_pause", "切换播放状态"),
                              ("prev", "播放上一个"), ("next", "播放下一个")):
            en, ko = desktop("media_control", f"已请求{label}。", action=action)
            self.assertIn("asked", en)
            self.assertIn("요청", ko)
        for action, label in (("seek_backward", "快退"), ("seek_forward", "快进"), ("seek_to", "跳转到")):
            for seconds in (0, 1, 37, 3620):
                en, ko = desktop("media_control", f"已请求{label} {seconds} 秒。", action=action, seconds=seconds)
                self.assertIn(f"{seconds} second", en)
                self.assertIn(f"{seconds}초", ko)
        for action in ("volume_up", "volume_down"):
            en, ko = desktop("media_control", "已发送媒体键。", action=action, steps=3)
            self.assertIn("3 times", en)
            self.assertIn("3번", ko)
        self.assertIn("already paused", desktop("media_control", "当前已经暂停。", action="pause")[0])
        self.assertIn("couldn't control", localized(("プレーヤーは操作できなかったよ。", "这次未能操作播放器。"))[0])
        self.assertIn("응답하지", desktop("media_control", "播放器未响应，请先核对播放状态。", failed=True)[1])

    def test_screen_sharing_acknowledgement(self):
        confirmed = localized(("画面共有を切ったよ。もう見えてないにゃ。", "屏幕共享关好了，我已经看不到了喵。"))
        requested = localized(("停止を頼んだけど、まだ確認できてないよ。", "已经请求停止，还没确认屏幕共享是否关闭。"))
        failed = localized(("画面共有の停止を送れなかったよ。手動で切ってね。", "关闭请求没能发出去，请手动关一下屏幕共享。"))
        self.assertIn("has stopped", confirmed[0])
        self.assertIn("종료됐어요", confirmed[1])
        self.assertIn("can't confirm", requested[0])
        self.assertIn("확인하지 못", requested[1])
        self.assertIn("manually", failed[0])
        self.assertIn("직접", failed[1])

    def test_site_name_port_and_decision_are_preserved(self):
        for label in ("网站 docs.example:8443", "「한글 & Co」的候选官网 docs.example:8443"):
            pending = localized(("初めてのサイトだよ。開いていい？", f"是否打开{label}？请在 45 秒内回复「确认」或「取消」。"))
            opened = localized(("ブラウザーにお願いしたよ。", f"已打开{label}。本次未能保存站点偏好。"))
            failed = localized(("サイトを開けなかったよ。", f"无法打开{label}，请检查本机应用。"))
            for reply in (*pending, *opened, *failed):
                self.assertIn("docs.example:8443", reply)
                if "한글" in label:
                    self.assertIn("한글 & Co", reply)
            self.assertIn("Want me to open", pending[0])
            self.assertIn("열까요", pending[1])
            self.assertNotIn("45", "".join(pending))
            self.assertIn("couldn't save", opened[0])
            self.assertIn("저장하지 못", opened[1])
            self.assertIn("couldn't open", failed[0])
            self.assertIn("열지 못", failed[1])
        for zh in ("正在等待确认是否打开网站 test.example。", "等待你下一句话确认是否打开网站 test.example。"):
            self.assertIn("Want me to open test.example?", localized(("初めてのサイトだよ。開いていい？", zh))[0])
        for zh in ("已打开网站 docs.example/private。", "已打开网站 docs.example。\n后续消息", "已打开网站 docs.example?key=private。"):
            self.assertNotIn("docs.example", localized(("ブラウザーにお願いしたよ。", zh))[0])

    def test_coherent_time_and_relative_dates_without_reading_the_clock_again(self):
        moment = datetime(2025, 1, 1, 0, 0, 3, tzinfo=timezone(timedelta(hours=9)))
        for question in ("今何時？", "What time is it?", "지금 몇 시야?", "몇 시예요?", "현재 시간 알려 주세요"):
            with self.subTest(question=question):
                for answer in localized(time_answer.clock_reply(question, now=moment)):
                    self.assertIn("00:00", answer)
        self.assertIn("00:00:03", localized(time_answer.clock_reply("지금 몇 시 몇 분 몇 초야?", now=moment))[0])
        for question in ("昨日は何曜日でしたか？", "What day was yesterday?", "어제는 무슨 요일이었어요?"):
            en, ko = localized(time_answer.clock_reply(question, now=moment))
            self.assertIn("Yesterday was Tuesday", en)
            self.assertIn("화요일이었어요", ko)
        for question in ("明日は何月何日？", "What date is tomorrow?", "내일은 몇 월 며칠이에요?"):
            en, ko = localized(time_answer.clock_reply(question, now=moment))
            self.assertIn("January 2, 2025", en)
            self.assertIn("2025년 1월 2일", ko)
        self.assertIn("오늘은", localized(time_answer.clock_reply("오늘 날짜 알려줘", now=moment))[1])

    def test_no_guessing_when_the_user_quotes_or_qualifies_a_time(self):
        for question in ("‘지금 몇 시야?’", "지금 몇 시야? 앱도 열어줘", "서울은 지금 몇 시야?",
                         "내일 몇 시에 만나?", "오늘 무슨 요일인지 알려줘 그리고 앱 열어", "몇 시야\n"):
            with self.subTest(question=question):
                self.assertIsNone(time_answer.clock_reply(question))


class ExplicitWebsiteDecision(unittest.IsolatedAsyncioTestCase):
    def test_four_languages_ask_only_about_the_correct_host(self):
        for raw in ("要打开 docs.example 吗？", "要打开 「使用指南」的官网 docs.example 吗？",
                    "是否打开网站 docs.example？请在 45 秒内回复「确认」或「取消」。"):
            for language in ("zh", "en", "ja", "ko", "en-zh", "ko-ja", "default"):
                with self.subTest(raw=raw, language=language):
                    question = local_reply("開いていい？", raw, language)
                    self.assertIn("docs.example", question)
                    self.assertNotRegex(question, "45|yes|cancel|确认|取消|취소|回答")
                    self.assertRegex(question, r"[?？]$")

    def test_natural_approval_only_for_the_previous_target(self):
        for text in ("嗯行啊", "嗯，行啊，打开吧！", "行啊", "开吧", "好的，帮我开一下", "好，开吧", "可以啊",
                     "赶紧开呀", "对，就是这个", "好好好，赶快打开它", "没问题，直接开吧", "可以，打开这个网站",
                     "打开就行了", "Yeah go ahead", "Yes, please", "Yep. Go ahead and open it!", "sure, do it",
                     "Okay, you can open it.", "Yes, you pass.", "of course, you can", "sure, go ahead",
                     "all right", "yeah you can open it", "うん、お願い", "いいよ開いて", "いいから開いて",
                     "はい、お願いします！", "はいはい、早く開いてよ",
                     "좋아요", "네, 열어 줘!", "응, 그거 열어주세요"):
            with self.subTest(text=text):
                self.assertTrue(companion_open.is_confirmation(text))
                self.assertFalse(companion_open.is_cancellation(text))
        for text in ("好像是", "行吗", "嗯，别打开", "如果我说行呢", "他说开吧", "开另一个", "去开QQ", "打开 abc.org",
                     "Yes, but hold on", "yeah, no", "Please don't", "If I said yes", "yes?", "yes and open this instead",
                     "you pass", "Okay, you can open another one.", "Yes, you pass?", "Say 'yes, you pass.'",
                     "「いいよ」", "うん、でも開かないで", "開いてもいい？", "네?", "응, 그거 말고", "알겠어. 열지 마"):
            with self.subTest(text=text):
                self.assertFalse(companion_open.is_confirmation(text))

    def test_natural_refusal(self):
        for text in ("算了", "先不用了", "别开了", "还是不要了", "No thanks", "nope", "Don't open it",
                     "never mind", "やめて", "やっぱりやめて", "열지 마세요"):
            with self.subTest(text=text):
                self.assertTrue(companion_open.is_cancellation(text))
                self.assertFalse(companion_open.is_confirmation(text))

    def test_recognize_only_complete_answers(self):
        for text in ("확인", "네", "예.", "열어 줘!", "열어주세요", "yes", "はい", "确认"):
            self.assertTrue(companion_open.is_confirmation(text), text)
            self.assertFalse(companion_open.is_cancellation(text), text)
        for text in ("취소", "취소해 주세요", "아니요", "열지 마세요", "cancel", "キャンセル", "取消"):
            self.assertTrue(companion_open.is_cancellation(text), text)
            self.assertFalse(companion_open.is_confirmation(text), text)
        for text in ("확인?", "네?", "yes?", "确认？", "はい？", "네, 취소", "네가 열어", "열어 주지 마", "‘확인’", "취소하지 마",
                     "취소한 거야?", "확\n인", "취소하고 다시 열어줘", "확인해 볼게", "확인해 줘", None):
            self.assertFalse(companion_open.is_confirmation(text), text)
            self.assertFalse(companion_open.is_cancellation(text), text)

    async def test_local_cancellation_requires_pending_action_and_never_launches(self):
        turn = SimpleNamespace(text="취소", names={"cancel_pending_action"}, used=set(), choice=None)
        fake = AsyncMock(return_value=companion_tools._result("已取消操作。"))
        client = Mock()
        with patch.object(companion_tools, "_owner_memory_turn", return_value=turn), \
                patch.object(companion_tools, "invoke", fake):
            pair = await companion_tools.direct_local_action(client)
        fake.assert_awaited_once_with(client, "cancel_pending_action", {})
        self.assertIn("취소", localized(pair)[1])
        self.assertNotIn("cancel_pending_action", companion_tools.offered("취소", pending=False))
        self.assertIn("confirm_pending_action", companion_tools.offered("확인", pending=True))
        self.assertNotIn("confirm_pending_action", companion_tools.offered("확인하지 마", pending=True))
