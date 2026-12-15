"""Local clock intents, with no credentials, storage, model, network or device."""
from datetime import datetime, timezone, timedelta
import unittest
from unittest.mock import patch

from jikimao_server import time_answer as local


ZONE = timezone(timedelta(hours=9))
NIGHT = datetime(2024, 12, 31, 23, 59, 58, tzinfo=ZONE)
MIDNIGHT = NIGHT + timedelta(seconds=2)


class ClockReplies(unittest.TestCase):
    def test_time_spoken_japanese_first_and_chinese_clock(self):
        for text in ("现在几点？", "现在几点了", "请问，现在是几点钟？", "极其猫，告诉我现在几点几分",
                     "报个时", "現在幾點鐘？", "今、何時？", "现 在 几 点 了 ？", "今 何 時 です か 。", "いまなんじ？", "ねえ、今何時？",
                     "今の時刻を教えてください", "What time is it?", "What’s the time right now?",
                     "Could you please tell me what time it is?", "Tell me the time, please."):
            with self.subTest(text=text):
                spoken, shown = local.clock_reply(text, now=NIGHT)
                self.assertIn("23時59分", spoken)
                self.assertIn("23:59", shown)
                self.assertNotIn("现在", spoken)
                self.assertNotIn("時", shown)

    def test_seconds_midnight_and_noon(self):
        for text in ("现在几点几分几秒？", "今は何時何分何秒ですか？", "いまなんじなんぷんなんびょう？"):
            ja, zh = local.clock_reply(text, now=NIGHT)
            self.assertIn("23時59分58秒", ja)
            self.assertIn("23:59:58", zh)
        for hour in (0, 12):
            ja, zh = local.clock_reply("现在几点了", now=MIDNIGHT.replace(hour=hour))
            self.assertIn(f"{hour}時ちょうど", ja)
            self.assertIn(f"{hour:02}:00", zh)
        ja, zh = local.clock_reply("What time is it now?", now=MIDNIGHT.replace(hour=6, minute=3))
        self.assertIn("6時3分", ja)
        self.assertIn("06:03", zh)

    def test_weekday_relative_to_local_calendar(self):
        for names, jp, cn in (
            (("昨天星期几？", "昨日は何曜日でしたか？", "What day was yesterday?"), "昨日は月曜日", "昨天是星期一"),
            (("今天是周几？", "星期几", "今 日 は 何 曜 日 で す か", "きょうはなんようび？",
              "What day of the week is it?", "What weekday is today?", "今は何曜日？",
              "Can you tell me what day it is?", "What’s the day of the week?"), "今日は火曜日", "今天是星期二"),
            (("明天是礼拜几？", "明天週幾？", "明日って何曜日？", "What day is tomorrow?", "What day will it be tomorrow?"),
             "明日は水曜日", "明天是星期三"),
            (("前天星期几", "一昨日は何曜日だったっけ？"), "一昨日は日曜日", "前天是星期日"),
        ):
            for text in names:
                with self.subTest(text=text):
                    ja, zh = local.clock_reply(text, now=NIGHT)
                    self.assertIn(jp, ja)
                    self.assertIn(cn, zh)

    def test_date_new_year_and_leap_year(self):
        for question in ("今天几号？", "今天是几月几日？", "今天的日期是什么？", "今天是几月几号？",
                         "今日の日付は？", "今日は何月何日ですか？", "きょうはなんにち？",
                         "What's the date today?", "What is today's date?", "What date is it?"):
            with self.subTest(text=question):
                for answer in local.clock_reply(question, now=MIDNIGHT):
                    self.assertIn("2025年1月1日", answer)
        for query, now, wanted in (
            ("明天是几号？", NIGHT, "2025年1月1日"),
            ("What will the date be tomorrow?", NIGHT, "2025年1月1日"),
            ("What was yesterday's date?", MIDNIGHT, "2024年12月31日"),
            ("昨日は何日でしたか？", datetime(2024, 3, 1, 0, 1, tzinfo=ZONE), "2024年2月29日"),
            ("明日の日付を教えて", datetime(2023, 2, 28, 23, 59, tzinfo=ZONE), "2023年3月1日"),
        ):
            with self.subTest(text=query):
                for answer in local.clock_reply(query, now=now):
                    self.assertIn(wanted, answer)

    def test_explicit_test_zone_and_posix_instant(self):
        for now in (MIDNIGHT, MIDNIGHT.timestamp()):
            self.assertIn("2024年12月31日", local.clock_reply("今天几号", now=now, tz=timezone.utc)[1])
            self.assertIn("星期三", local.clock_reply("今天周几", now=now, tz=ZONE)[1])
        self.assertIn("00:00", local.clock_reply("几点了", now=MIDNIGHT.replace(tzinfo=None), tz=ZONE)[1])
        self.assertIsNone(local.clock_reply("现在几点", now=float("nan")))

    def test_each_minute_and_weekday_rollover(self):
        for minute in range(1440):
            now = MIDNIGHT + timedelta(minutes=minute)
            ja, zh = local.clock_reply("今何時？", now=now)
            self.assertIn(f"{now.hour}時", ja)
            self.assertIn(f"{now.hour:02}:{now.minute:02}", zh)
        for day in range(7):
            now = MIDNIGHT + timedelta(days=day)
            ja, zh = local.clock_reply("明天星期几？", now=now)
            self.assertIn("木金土日月火水"[day] + "曜日", ja)
            self.assertIn("星期" + "四五六日一二三"[day], zh)

    def test_non_questions_foreign_timezones_quotes_plans_and_multi_intents(self):
        with patch.object(local, "_clock", side_effect=AssertionError):
            for text in (
                None, "", " ", "📅", "时间", "几点", "昨天", "明天", "几号", "日期", "现在什么时候放假？",
                "明天几点？", "明天几点提醒我？", "现在几点，五分钟后提醒我", "帮我定个今天七点的提醒",
                "几点了，下一集要播了吗", "现在都几点了！", "你知道现在几点了吗？", "这都几点了还不睡",
                "翻译成中文：今何時？", "“现在几点？”", "「明日は何曜日？」", "我说『今天星期几』",
                "现在几点\n", "现在\u200b几点", "现在几点？明天星期几？", "现在几点再说一次", "昨天几点聊的？",
                "今天有何安排？", "现在东京几点？", "纽约现在几点？", "北京时间现在几点？", "UTC 现在几点",
                "昨晚我们一起看番到几点？", "现在播放到几点几分？", "打开日历", "打开时钟", "报一下时间表",
                "今何時だと思ってるの？", "今日の予定は？", "東京は今何時？", "明日は何時ですか？",
                "今何時？あとで教えて", "明日何時に起こして", "今日見たアニメは？", "今日は何の日？",
                "What day is tomorrow's meeting?", "What is tomorrow?", "What time is it in Paris?",
                "What day is yesterday or tomorrow?", "What time is our show?", "What time was it?",
                "What time is it? Set a timer.", "Tell me 'what time is it?'", "What time do you think it is?",
                "What date does the season premiere?", "What's today's date and time?", "now" * 80,
            ):
                with self.subTest(text=text):
                    self.assertIsNone(local.clock_reply(text))
