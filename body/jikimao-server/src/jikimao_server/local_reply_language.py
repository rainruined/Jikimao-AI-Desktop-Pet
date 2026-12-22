"""Offline speech and captions for completed local turns. Never dispatch an action here."""

import re
from datetime import date

from .conversation_language import language_pair
from .desktop_controls.feedback import desktop_lines
from .memory_scope import DEFAULT_ROLE, current_role


# The caption carries the actual result. The spoken shorthand can omit details
# such as whether a window was verified or whether a send key was pressed.
_LINES = {
    "刚才我核对到了这个文件夹的窗口，可能被其他窗口挡住了。":
        ("I saw the folder window earlier. It may be behind another window.",
         "아까 폴더 창을 확인했어요. 다른 창 뒤에 가려져 있을 수도 있어요."),
    "刚刚我试着打开了，窗口有没有弹出来我还看不到。":
        ("I tried to open it, but I can't tell if the window appeared.",
         "열어 보긴 했는데 창이 떴는지는 확인할 수 없어요."),
    "可能是我听错了名字。要我再找找吗？":
        ("I may have misheard the name. Should I look again?", "이름을 잘못 들었나 봐요. 다시 찾아볼까요?"),
    "我能打开本机文件夹、常用文件和已安装的应用。告诉我路径或应用名就行。":
        ("I can open folders, common file types and installed apps. Tell me the path or app name.",
         "이 컴퓨터의 폴더와 일반 파일, 설치된 앱을 열 수 있어요. 경로나 앱 이름을 알려 주세요."),
    "没听清要打开哪个，还没执行。说名字里的几个字就行。":
        ("I haven't opened anything yet. Could you give me part of the name?",
         "아직 아무것도 열지 않았어요. 이름의 일부만 알려 주실래요?"),
    "我没听清名字，还没打开。能再说一下名字吗？":
        ("I didn't catch the name, so I haven't opened it. Could you repeat it?",
         "이름을 잘 못 들어서 아직 열지 않았어요. 다시 말해 주실래요?"),
    "我还没找到喵，要再找找吗？": ("I haven't found it yet. Keep looking?", "아직 못 찾았어요. 더 찾아볼까요?"),
    "我用这个名字没有找到喵。": ("I couldn't find anything by that name.", "그 이름으로는 찾지 못했어요."),
    "我找到了几个，你要第几个呀？":
        ("I found a few matches. Which number do you want?", "몇 가지 찾았어요. 몇 번째를 열까요?"),
    "你说的是这一个吗？": ("Is this the one you meant?", "이걸 말씀하신 건가요?"),
    "刚才的情况已变化，我就先没打开。":
        ("Something changed, so I didn't open it.", "상황이 달라져서 열지 않았어요."),
    "有几个应用名字很像，能再说几个字吗？":
        ("Several apps have similar names. Could you give me a bit more of the name?",
         "이름이 비슷한 앱이 여러 개예요. 이름을 조금 더 알려 주실래요?"),
    "这次没能打开喵。": ("I couldn't open it.", "이번에는 열지 못했어요."),
    "好啦，已经让电脑启动这个应用了。": ("I've asked the app to start.", "앱 실행을 요청했어요."),
    "好啦，已经让电脑启动浏览器了。": ("I've asked the browser to start.", "브라우저 실행을 요청했어요."),
    "后面那个问题，我暂时没能答上来。": ("I couldn't answer the other question just now.", "뒤에 하신 질문은 지금 답하지 못했어요."),
    "我让浏览器打开网页啦。": ("I asked the browser to open the page.", "브라우저에 페이지 열기를 요청했어요."),
    "我让浏览器打开搜索结果啦。": ("I asked the browser to show the results.", "브라우저에 검색 결과 열기를 요청했어요."),
    "要打开这个网站吗？": ("Want me to open this site?", "이 사이트를 열까요?"),
    "我没能确认操作结果，请看一下窗口。": ("I couldn't verify the result. Please check the window.", "결과를 확인하지 못했어요. 창을 확인해 주세요."),
    "文件夹打开啦。": ("The folder is open.", "폴더가 열렸어요."),
    "我请求打开了这个文件夹，但还没看到对应的窗口。":
        ("I asked to open the folder, but I haven't seen its window yet.",
         "폴더를 열어 달라고 요청했지만 아직 해당 창은 확인하지 못했어요."),
    "找到了，我来打开这个文件夹。": ("I found the folder and asked to open it.", "폴더를 찾아서 열기를 요청했어요."),
    "我来打开这个文件。": ("I've asked to open the file.", "파일 열기를 요청했어요."),
    "已请求关闭该窗口，请留意保存提示。":
        ("I asked the window to close. Watch for a save prompt.", "창을 닫아 달라고 요청했어요. 저장 안내가 뜨는지 확인해 주세요."),
    "已向核对过的进程发出终止请求。":
        ("I sent a termination request to the verified process.", "확인한 프로세스에 종료 요청을 보냈어요."),
    "已输入文字，未按发送键。": ("I typed the text without sending it.", "글자만 입력하고 전송 키는 누르지 않았어요."),
    "已输入文字并按下指定发送键，请在目标窗口核对。":
        ("I typed the text and pressed the send key. Please check the window.",
         "글자를 입력하고 지정한 전송 키를 눌렀어요. 해당 창에서 결과를 확인해 주세요."),
    "已按下指定快捷键。": ("I pressed the shortcut you requested.", "요청하신 단축키를 눌렀어요."),
    "可能已输入部分文字，后续操作已停止，请先核对窗口。":
        ("I stopped after a possible partial entry. Check the window before trying again.",
         "일부만 입력됐을 수 있어 멈췄어요. 먼저 창을 확인해 주세요."),
    "「管理窗口、浏览器标签页和应用」未开启，未关闭应用。":
        ("Window controls are off, so I didn't close the app.", "창 제어가 꺼져 있어서 앱을 닫지 않았어요."),
    "媒体控制已在设置中关闭，这次没有操作。":
        ("Media controls are off, so I didn't take any action.", "미디어 제어가 꺼져 있어서 조작하지 않았어요."),
    "键盘控制已在设置中关闭，这次没有操作。":
        ("Keyboard controls are off, so I didn't press any keys.", "키보드 제어가 꺼져 있어서 키를 누르지 않았어요."),
    "该功能已在设置中关闭。": ("This feature is off in settings.", "설정에서 이 기능이 꺼져 있어요."),
    "当前已经暂停。": ("Playback is already paused.", "이미 일시 정지 상태예요."),
    "当前已经在播放。": ("It's already playing.", "이미 재생 중이에요."),
    "已请求继续播放。": ("I asked the player to resume.", "재생을 다시 시작하도록 요청했어요."),
    "已请求暂停。": ("I asked the player to pause.", "일시 정지를 요청했어요."),
    "已请求切换播放状态。": ("I asked the player to toggle playback.", "재생과 일시 정지 전환을 요청했어요."),
    "已请求播放上一个。": ("I asked the player to play the previous item.", "이전 항목 재생을 요청했어요."),
    "已请求播放下一个。": ("I asked the player to play the next item.", "다음 항목 재생을 요청했어요."),
    "已发送系统静音切换键。": ("I pressed the system mute toggle.", "시스템 음소거 전환 키를 눌렀어요."),
    "这次未能操作播放器。": ("I couldn't control the player this time.", "이번에는 플레이어를 제어하지 못했어요."),
    "有多个播放会话，请指定播放器或浏览器，并只保留一个目标。":
        ("I found several playback sessions. Leave just one active or specify a player or browser.",
         "재생 세션이 여러 개예요. 대상 하나만 남기거나 플레이어나 브라우저를 지정해 주세요."),
    "没有找到匹配的播放会话，请先在目标播放器或网页播放媒体。":
        ("No matching playback session found. Start playback in the app or page first.",
         "해당 재생 세션을 찾지 못했어요. 먼저 앱이나 웹페이지에서 재생해 주세요."),
    "这个媒体没有可跳转的播放进度。": ("I can't seek in this media.", "이 미디어는 재생 위치를 바꿀 수 없어요."),
    "当前网页或播放器不支持这项媒体操作。":
        ("This page or player doesn't support that control.", "이 페이지나 플레이어는 해당 기능을 지원하지 않아요."),
    "当前网页或播放器没有接受这项操作。":
        ("The page or player didn't accept the request.", "페이지나 플레이어가 요청을 받아들이지 않았어요."),
    "暂时无法核对播放器进度。": ("I can't check the playback position right now.", "지금은 재생 위치를 확인할 수 없어요."),
    "播放器窗口已变化，已停止本次操作。": ("The player window changed, so I stopped.", "플레이어 창이 바뀌어서 조작을 멈췄어요."),
    "桌面操作超时，已停止后续操作。": ("The desktop action timed out, so I stopped.", "응답 시간이 초과되어 남은 작업을 멈췄어요."),
    "桌面操作未完成，请检查窗口与本地设置，勿自动重试。":
        ("The action didn't finish. Check the window and local settings before trying again.",
         "작업을 마치지 못했어요. 다시 시도하기 전에 창과 로컬 설정을 확인해 주세요."),
    "屏幕共享关好了，我已经看不到了喵。":
        ("Screen sharing has stopped. I can no longer see your screen.", "화면 공유가 종료됐어요. 이제 화면이 보이지 않아요."),
    "关闭请求没能发出去，请手动关一下屏幕共享。":
        ("I couldn't send the stop request. Please turn off screen sharing manually.",
         "중지 요청을 보내지 못했어요. 화면 공유를 직접 꺼 주세요."),
    "已经请求停止，还没确认屏幕共享是否关闭。":
        ("I asked to stop screen sharing, but I can't confirm it's off yet.",
         "화면 공유 중지를 요청했지만 아직 종료 여부를 확인하지 못했어요."),
    "没听清网站名，告诉我名字就可以。": ("I didn't catch the site name. Could you repeat it?", "사이트 이름을 다시 말해 주실래요?"),
    "「联网查资料」已关闭，没能查找这个官网。":
        ("Web search is off, so I couldn't look up the official site.", "웹 검색이 꺼져 있어서 공식 사이트를 찾을 수 없었어요."),
    "会话已变化，取消打开。": ("The session changed, so I didn't open it.", "세션이 바뀌어서 열지 않았어요."),
    "联网设置已变化，未执行搜索。": ("Web settings changed, so I didn't search.", "웹 설정이 바뀌어서 검색하지 않았어요."),
    "请提供有效的 HTTP 或 HTTPS 网页地址。":
        ("Please give me a valid HTTP or HTTPS address.", "올바른 HTTP 또는 HTTPS 주소를 알려 주세요."),
    "没有等待确认的操作。": ("There's nothing waiting for confirmation.", "확인을 기다리는 작업이 없어요."),
    "请求已过期。": ("That request has expired.", "요청이 만료됐어요."),
    "没有收到明确同意，已取消操作。": ("I left it closed.", "열지 않았어요."),
    "已取消操作。": ("I cancelled the request.", "요청을 취소했어요."),
    "本次操作已取消。": ("The action was cancelled.", "작업이 취소됐어요."),
}


# Never read out an arbitrary diagnostic, path, or fragment of typed text.
_ERRORS = {
    "同じ名前のアプリが複数あるよ。正式名を教えてね。":
        ("Several apps have that name. Please give me the full name.", "이름이 같은 앱이 여러 개예요. 전체 이름을 알려 주세요."),
    "アプリが見つからなかったよ。スタートメニューの名前を教えてね。":
        ("I couldn't find the app. What name appears in the Start menu?", "앱을 찾지 못했어요. 시작 메뉴에 표시되는 이름을 알려 주세요."),
    "このアプリは開けないよ。": ("I can't open this app.", "이 앱은 열 수 없어요."),
    "アプリを起動できなかったよ。": ("I couldn't start the app.", "앱을 실행하지 못했어요."),
    "いくつか見つかったよ。何番目がいい？": _LINES["我找到了几个，你要第几个呀？"],
    "一つ候補が見つかったよ。これなら「一番」と言ってね。": _LINES["你说的是这一个吗？"],
    "同じ名前のフォルダーがあるよ。ドライブ名も教えてね。":
        ("Several folders have that name. Which drive should I use?", "같은 이름의 폴더가 여러 개예요. 드라이브를 알려 주세요."),
    "どのプレーヤーかな？　対象を一つに絞ってね。": _LINES["有多个播放会话，请指定播放器或浏览器，并只保留一个目标。"],
    "再生中のプレーヤーが見つからないよ。先に動画を開いてね。": _LINES["没有找到匹配的播放会话，请先在目标播放器或网页播放媒体。"],
    "見つからなかったよ。別のキーワードで探してみよう。":
        ("I couldn't find it. Let's try another keyword.", "찾지 못했어요. 다른 검색어로 찾아볼까요?"),
    "その場所やファイルの種類は開けないよ。":
        ("I can't open that location or file type.", "그 위치나 파일 형식은 열 수 없어요."),
    "この操作は設定でオフになってるよ。": _LINES["该功能已在设置中关闭。"],
    "この動画では再生位置を変えられないよ。": _LINES["这个媒体没有可跳转的播放进度。"],
    "このプレーヤーはその操作に対応していないよ。": _LINES["当前网页或播放器不支持这项媒体操作。"],
    "プレーヤーが操作を受け付けなかったよ。": _LINES["当前网页或播放器没有接受这项操作。"],
    "入力が途中で止まったかもしれないよ。確認してね。": _LINES["可能已输入部分文字，后续操作已停止，请先核对窗口。"],
    "操作するウィンドウを手前に出して、もう一度お願いね。":
        ("Bring the target window to the front and try again.", "대상 창을 앞으로 가져온 다음 다시 시도해 주세요."),
    "応答がないよ。再生状態を確認してね。":
        ("The player didn't respond. Please check playback.", "플레이어가 응답하지 않아요. 재생 상태를 확인해 주세요."),
    "状態が変わったから、操作を中止したよ。":
        ("The state changed, so I stopped the action.", "상태가 바뀌어서 작업을 멈췄어요."),
    "うまく操作できなかったよ。": ("I couldn't complete that action.", "작업을 완료하지 못했어요."),
    "サイトを開けなかったよ。": ("I couldn't open the site.", "사이트를 열지 못했어요."),
    "ブラウザーを開けなかったよ。": ("I couldn't open the browser.", "브라우저를 열지 못했어요."),
    "開けなかったよ。": ("I couldn't open it.", "열지 못했어요."),
    "取り消せなかったよ。": ("I couldn't cancel that request.", "요청을 취소하지 못했어요."),
}
_UNKNOWN = ("Please check the result on your desktop.", "컴퓨터에서 결과를 확인해 주세요.")

_DAYS = {
    "前天": ("The day before yesterday was", "그저께는"),
    "昨天": ("Yesterday was", "어제는"),
    "今天": ("Today is", "오늘은"),
    "明天": ("Tomorrow is", "내일은"),
    "后天": ("The day after tomorrow is", "모레는"),
}
_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = "January February March April May June July August September October November December".split()


def _clock(text: str):
    # Use the original local instant, even if the turn crosses midnight.
    if match := re.fullmatch(r"现在是 ((?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?) 喵。", text):
        return f"It's {match[1]}.", f"지금은 {match[1]}입니다."
    if match := re.fullmatch(r"(前天|昨天|今天|明天|后天)是星期([一二三四五六日])喵。", text):
        en, ko = _DAYS[match[1]]
        day = "一二三四五六日".index(match[2])
        ending = "이었어요" if match[1] in ("前天", "昨天") else "이에요"
        return f"{en} {_WEEKDAYS[day]}.", f"{ko} {'월화수목금토일'[day]}요일{ending}."
    if match := re.fullmatch(r"(前天|昨天|今天|明天|后天)是([0-9]{1,4})年([0-9]{1,2})月([0-9]{1,2})日喵。", text):
        en, ko = _DAYS[match[1]]
        year, month, day = map(int, match.groups()[1:])
        try:
            date(year, month, day)
        except ValueError:
            return None
        ending = "이었어요" if match[1] in ("前天", "昨天") else "이에요"
        return f"{en} {_MONTHS[month - 1]} {day}, {year}.", f"{ko} {year}년 {month}월 {day}일{ending}."


def _playback(text: str):
    if match := re.fullmatch(r"已请求(快进|快退|跳转到) ([0-9]{1,6}) 秒。", text):
        direction, seconds = match.groups()
        action = {"快进": "skip forward", "快退": "rewind", "跳转到": "jump to"}[direction]
        unit = "second" if seconds == "1" else "seconds"
        ko = {"快进": "앞으로", "快退": "뒤로", "跳转到": "지점으로"}[direction]
        return f"I asked the player to {action} {seconds} {unit}.", f"{seconds}초 {ko} 이동을 요청했어요."
    if match := re.fullmatch(r"已发送系统音量(增大|减小)键 ([0-9]{1,2}) 次。", text):
        direction, number = match.groups()
        key = "up" if direction == "增大" else "down"
        ko = "높이기" if direction == "增大" else "낮추기"
        unit = "time" if number == "1" else "times"
        return f"I pressed the volume {key} key {number} {unit}.", f"볼륨 {ko} 키를 {number}번 눌렀어요."
    if match := re.fullmatch(r"已发送媒体键 (play|pause|play_pause|next|prev)，共 ([0-9]{1,2}) 次。", text):
        key, number = match.groups()
        en = {"play": "play", "pause": "pause", "play_pause": "play/pause", "next": "next", "prev": "previous"}[key]
        ko = {"play": "재생", "pause": "일시 정지", "play_pause": "재생/일시 정지", "next": "다음", "prev": "이전"}[key]
        unit = "time" if number == "1" else "times"
        return f"I pressed the {en} key {number} {unit}.", f"{ko} 키를 {number}번 눌렀어요."


# Validated display labels only, never extract a URL path or search query.
_SITE = r"[\w .·・&+ー-]{1,60}"
_HOST = r"[A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?"


def site_question(text: str):
    """Keep the host visible in every language, even for an older pending receipt."""
    site = rf"(?:「({_SITE})」的(?:候选)?官网 )?({_HOST})"
    match = re.fullmatch(rf"要打开 {site} 吗？", text)
    if not match:
        match = re.fullmatch(
            rf"(?:是否打开|正在等待确认是否打开|等待你下一句话确认是否打开)(?:网站 )?{site}"
            r"(?:。|？请在 \d+ 秒内回复「确认」或「取消」。)", text)
    if not match:
        return None
    name, host = match.groups()
    return {
        "zh": f"要打开「{name}」的官网 {host} 吗？" if name else f"要打开 {host} 吗？",
        "ja": f"「{name}」のサイト {host} を開く？" if name else f"{host} を開く？",
        "en": f"Want me to open {host} for {name}?" if name else f"Want me to open {host}?",
        "ko": f"‘{name}’ 사이트 {host} 열까요?" if name else f"{host} 열까요?",
    }


def _website(text: str):
    if match := re.fullmatch(rf"没能核实「({_SITE})」的官网，已打开官网搜索结果。", text):
        return (f"I couldn't verify the official site for {match[1]}, so I asked the browser to show search results.",
                f"‘{match[1]}’ 공식 사이트를 확인하지 못해 브라우저에 검색 결과를 요청했어요.")
    if match := re.fullmatch(rf"已打开 ({_HOST}) 的搜索结果。", text):
        return f"I asked the browser to show search results on {match[1]}.", f"브라우저에 {match[1]} 검색 결과를 요청했어요."
    match = re.fullmatch(rf"(已打开|无法打开)"
                         rf"(?:网站 |「({_SITE})」的(?:候选)?官网 )({_HOST})(。"
                         r"|，请检查本机应用。|。本次未能保存站点偏好。)", text)
    if not match:
        return None
    action, name, host, ending = match.groups()
    en = f"{host} (a possible official site for {name})" if name else host
    ko = f"‘{name}’의 공식 사이트 후보 {host}" if name else host
    if action == "无法打开" and ending.startswith("，"):
        return f"I couldn't open {en}. Please check the browser.", f"{ko} 페이지를 열지 못했어요. 브라우저를 확인해 주세요."
    if action == "已打开" and ending.startswith("。"):
        en = f"I asked the browser to open {en}."
        ko = f"브라우저에 {ko} 페이지를 열어 달라고 요청했어요."
        if ending != "。":
            en += " I couldn't save that site preference."
            ko += " 이 사이트 설정은 저장하지 못했어요."
        return en, ko


def local_reply(ja: str, zh: str, language: str) -> str:
    """Render a receipt from its verified source, without querying a model."""
    if pair := language_pair(language):
        return "\n".join(receipt_rows(ja, zh, pair))
    if question := site_question(zh):
        return question.get(language, question["ja"] + "\n" + question["zh"])
    if language not in ("en", "ko"):
        return {"ja": ja, "zh": zh}.get(language, f"{ja}\n{zh}")
    if lines := desktop_lines(zh):
        return lines[1 if language == "en" else 2]
    pair = _LINES.get(zh) or _clock(zh) or _playback(zh) or _website(zh) or _ERRORS.get(ja, _UNKNOWN)
    return pair[0 if language == "en" else 1]


def receipt_rows(ja: str, zh: str, languages: tuple[str, str]) -> tuple[str, str]:
    """Translate the original result before adjusting the cat's stock phrasing."""
    first, second = languages
    rows = local_reply(ja, zh, first), local_reply(ja, zh, second)
    if current_role() == DEFAULT_ROLE or (zh not in _LINES and not _clock(zh)):
        return rows

    def neutral(line):
        return re.sub(r" ?喵(?=[。，])|にゃ(?=。)", "", line)

    return neutral(rows[0]), neutral(rows[1])


def append_caption(previous: str, line: str, language: str) -> str:
    """Keep sentence boundaries in both single-chat and group history."""
    if not previous or not line:
        return previous or line
    if language_pair(language):
        # An empty translation still occupies its own line. Preserve the
        # separator even when the preceding pair ends in an empty row.
        return previous + "\n" + line
    if "\n" in line and not previous.endswith("\n"):
        return previous + "\n" + line
    gap = " " if language in ("en", "ko") and not previous[-1].isspace() and not line[0].isspace() else ""
    return previous + gap + line
