"""Short desktop replies in Chinese, Japanese, English and Korean."""
from dataclasses import dataclass
import re
from time import monotonic
import unicodedata


@dataclass(frozen=True)
class LaunchReceipt:
    """One turn of status only. No target, path, arguments or retry capability."""
    number: int
    expires: float
    reply: tuple[str, str]


def launch_receipt(number, failure=None, *, visible=False):
    if visible:
        return LaunchReceipt(number, monotonic() + 90, (
            "さっきそのフォルダーのウィンドウは確認できたよ。ほかの窓の後ろにあるかも。",
            "刚才我核对到了这个文件夹的窗口，可能被其他窗口挡住了。"))
    reply = failure or (
        "さっき開こうとしたんだけど、そっちに出てるかは分からないよ。",
        "刚刚我试着打开了，窗口有没有弹出来我还看不到。",
    )
    return LaunchReceipt(number, monotonic() + 90, reply)


_FOLLOW_UP = re.compile(
    r"(?:(?:那|你|刚才|刚刚|你刚才)?(?:怎么|为什么|为啥)?(?:你)?(?:还是|还|又|一直|依然|仍然)?"
    r"(?:没(?:有|能|给我)?打开|没开|没启动|没弹出来|打不开|不能打开|不开|没反应|不帮我打开|没帮我打开)"
    r"(?:它|文件夹|文件|应用|软件)?(?:呢|啊|呀|吗|诶|哦|吧)?|"
    r"(?:なんで|どうして|なぜ|まだ)?(?:開けてくれない|開いてくれない|開けてない|開いてない|開かない|開かなかった|開けない)"
    r"(?:の|のか|んですか|のですか|んだ|けど)?|whydid(?:n'tyou|younot)openit|"
    r"(?:it)?(?:still)?(?:didn't|didnot|won't|isn't)open)", re.I,
)
_CAPABILITY = re.compile(
    r"(?:(?:你|你到底|你是不是)?(?:能|可以|会|能不能|可不可以|会不会|支持|只能|只会|只可以)"
    r"(?:帮我)?(?:打开|启动)(?:本机的?|本地的?|电脑上的?)?(?:文件夹|文件|应用|软件|浏览器)(?:吗|么|嘛|呢)?|"
    r"(?:为什么|怎么|为啥)你?(?:不能打开|打不开)(?:文件夹|文件|软件|应用)|"
    r"(?:フォルダー?|ファイル|アプリ)(?:は|を|が)?(?:開ける|開けます|開けない|開けないんです|起動できる)(?:の|か|のか)?)"
)


def launch_status(text, session):
    """Status questions take precedence over any verb in the complaint."""
    if len(text) > 240:
        return None
    line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。、!?,")
    previous = session.last_launch
    clauses = [v for v in re.split(r"[。!?,、]+", line) if v]
    if previous and previous.number == session.number - 1 and previous.expires >= monotonic():
        if clauses and _FOLLOW_UP.fullmatch(clauses[-1]):
            return previous.reply
        if (any(re.fullmatch(r"(?:何で|なんで|なぜ|どうして)(?:まだ|それが)?(?:できない|出来ない|開けない|だめ|ダメ|開かない)(?:の|んですか|んだ|のよ)?"
                             r"|(?:那|你)?(?:怎么|为啥|为什么)(?:还|又|还是)?(?:不行|不可以|做不到|打不开|没找到|找不到)(?:呢|啊|呀)?", v)
                for v in clauses) and not re.search(r"開いて|開けて|打开|启动|起動|探して|帮我", line)):
            if "没找到" in previous.reply[1] or "没有找到" in previous.reply[1]:
                return ("名前を聞き違えたかも。もう一度探してみようか？",
                        "可能是我听错了名字。要我再找找吗？")
            return previous.reply
    if _CAPABILITY.fullmatch(line):
        return ("フォルダーや普通のファイル、アプリも開けるよ。場所か名前を教えてね。",
                "我能打开本机文件夹、常用文件和已安装的应用。告诉我路径或应用名就行。")


def launch_explanation(text, session):
    """Give a local clarification if a launch request couldn't be interpreted."""
    if len(text) > 240:
        return None
    line = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).strip("。、!?,")
    if re.search(r"不要|别|怎么|如何|翻译|为什么|假如|如果|之前|上次|你说|我说|他说|她说|"
                 r"なんで|どうして|もし|例えば|さっき|昨日|しないで|ないで|翻訳|って言|https?://|[「『“]", line):
        return None
    if (re.search(r"(?:[ドト]ライブ|フォルダ|ディレクトリ|ファイル).{0,90}(?:開けて|開いて|あけて|ひらいて)", line)
            and re.search(r"(?:て|ください|ほしい|ますか|ませんか|くれる|くれ|でしょうか|お願い|いいかな|いいですか)$", line)
            or re.fullmatch(r"(?:你|请|帮我|可以|能不能|能否|现在|麻烦|给我){0,6}(?:打开|开一下)"
                            r"(?:一下)?(?:[a-z]盘.{0,80}|文件夹|文件|目录|应用|软件)(?:吗|吧)?", line, re.I)):
        reply = ("まだ開いてないよ。名前の一部だけでいいから、教えてね。",
                "没听清要打开哪个，还没执行。说名字里的几个字就行。")
        session.last_launch = launch_receipt(session.number, reply)
        return reply
    return None


# Fixed desktop results, in spoken Japanese, English and Korean. No argument,
# window title, chat recipient or typed text belongs in these receipts.
_DESKTOP_LINES = {
    "没有找到指定应用的可操作窗口。": (
        "そのアプリのウィンドウが見つからないよ。", "I couldn't find a window I can close for that app.",
        "닫을 수 있는 해당 앱 창을 찾지 못했어요."),
    "这个应用有多个窗口，请指定第几个，或先选中要关的窗口。": (
        "同じアプリのウィンドウがいくつかあるよ。何番目を閉じる？",
        "That app has several windows. Give me a number or select the one to close.",
        "이 앱에 창이 여러 개 있어요. 몇 번째 창인지 말하거나 닫을 창을 선택해 주세요."),
    "目标应用的窗口已变化，这次没有关闭。": (
        "ウィンドウが変わったので閉じなかったよ。", "The window changed, so I left it open.",
        "창이 바뀌어서 닫지 않았어요."),
    "已关闭刚才打开的应用窗口。": (
        "さっき開いたアプリのウィンドウを閉じたよ。", "I closed the app window I just opened.",
        "방금 연 앱 창을 닫았어요."),
    "无法确认刚才打开的应用窗口，请直接说出应用名称。": (
        "さっき開いたウィンドウを特定できなかったよ。アプリの名前を教えてね。",
        "I couldn't identify the app window I just opened. Tell me the name of the app.",
        "방금 연 앱 창을 확인하지 못했어요. 앱 이름을 알려 주세요."),
    "还不能确认应用窗口已关闭，请检查保存提示或系统托盘。": (
        "アプリのウィンドウが閉じたかまだ確認できないよ。保存の確認画面やシステムトレイを見てね。",
        "I can't yet confirm that the app window closed. Check for a save prompt or look in the system tray.",
        "앱 창이 닫혔는지 아직 확인할 수 없어요. 저장 안내나 시스템 트레이를 확인해 주세요."),
    "请明确要关闭的窗口。": (
        "どのウィンドウを閉じるか教えてね。", "Which window should I close?", "어느 창을 닫을까요?"),
    "「管理窗口、浏览器标签页和应用」未开启，这次没有操作。": (
        "ウィンドウ、ブラウザーのタブ、アプリの操作がオフだから、何もしてないよ。",
        "Window, tab and app controls are off. I didn't take any action.",
        "창, 브라우저 탭, 앱 제어가 꺼져 있어 아무 작업도 하지 않았어요."),
    "已切换到指定浏览器窗口。": (
        "そのブラウザーのウィンドウに切り替えたよ。", "I switched to that browser window.", "해당 브라우저 창으로 전환했어요."),
    "已切换到指定浏览器标签页。": (
        "そのタブに切り替えたよ。", "I switched to that tab.", "해당 탭으로 전환했어요."),
    "已切换到指定标签页，浏览器窗口仍在后台。": (
        "指定されたタブに切り替えたよ。ブラウザーは後ろにあるよ。",
        "I switched to that tab. The browser is still in the background.",
        "지정한 탭으로 전환했어요. 브라우저 창은 아직 백그라운드에 있어요."),
    "已请求关闭指定浏览器窗口，请留意保存提示。": (
        "ウィンドウを閉じるように頼んだよ。保存の確認に気をつけてね。",
        "I asked the browser to close that window. Watch for a save prompt.",
        "해당 브라우저 창을 닫도록 요청했어요. 저장 안내가 뜨는지 확인해 주세요."),
    "已请求关闭指定浏览器标签页，请留意保存提示。": (
        "タブを閉じるように頼んだよ。保存の確認に気をつけてね。",
        "I asked the browser to close that tab. Watch for a save prompt.",
        "해당 탭을 닫도록 요청했어요. 저장 안내가 뜨는지 확인해 주세요."),
    "已核实，当前桌面上指定的浏览器窗口已全部关闭。": (
        "このデスクトップで指定されたブラウザーのウィンドウが全部閉じたのを確認したよ。",
        "I confirmed that all the browser windows you specified are closed on this desktop.",
        "현재 데스크톱에서 지정한 브라우저 창이 모두 닫힌 걸 확인했어요."),
    "无法确认全部浏览器窗口已关闭，请检查剩余窗口和保存提示。": (
        "全部閉じたか確認できなかったよ。残っているウィンドウや保存の確認画面を見てね。",
        "I couldn't confirm that all the browser windows closed. Check for open windows and save prompts.",
        "브라우저 창이 모두 닫혔는지 확인하지 못했어요. 남아 있는 창과 저장 안내를 확인해 주세요."),
    "有浏览器窗口处于敏感状态、弹出提示或无法核实，未批量关闭。": (
        "まとめて閉じるのはやめたよ。機密情報や確認画面が表示されているか、状態を確認できないウィンドウがあるよ。",
        "I didn't close the windows together. One showed sensitive content or a prompt, or I couldn't verify its state.",
        "민감한 화면이나 확인 창이 떠 있거나 상태를 확인할 수 없는 브라우저 창이 있어 한꺼번에 닫지 않았어요."),
    "没有能确认的上一个网页，请指定浏览器或标签页。": (
        "直前に開いたページを特定できなかったよ。ブラウザーかタブを教えてね。",
        "I couldn't identify the last page. Which browser or tab do you mean?",
        "직전에 연 페이지를 확인하지 못했어요. 브라우저나 탭을 지정해 주세요."),
    "已关闭刚才打开的网页。": (
        "さっき開いたページを閉じたよ。", "I closed the page I just opened.", "방금 연 페이지를 닫았어요."),
    "已关闭指定网页。": (
        "指定されたページを閉じたよ。", "I closed the page you specified.", "지정한 페이지를 닫았어요."),
    "无法核实目标网页的地址，请先选中该网页再试。": (
        "ページのアドレスを確認できなかったよ。そのタブを選んでから、もう一度試してね。",
        "I couldn't verify the page address. Select its tab and try again.",
        "페이지 주소를 확인하지 못했어요. 해당 탭을 선택한 뒤 다시 시도해 주세요."),
    "还不能确认网页已关闭，请检查浏览器和保存提示。": (
        "ページが閉じたかまだ確認できないよ。ブラウザーや保存の確認画面を見てね。",
        "I can't yet confirm that the page closed. Check the browser for a save prompt.",
        "페이지가 닫혔는지 아직 확인할 수 없어요. 브라우저와 저장 안내를 확인해 주세요."),
    "没有找到符合条件的浏览器窗口。": (
        "そのブラウザーのウィンドウが見つからないよ。", "I couldn't find that browser window.", "해당 브라우저 창을 찾지 못했어요."),
    "没有找到符合条件的浏览器标签页。": (
        "そのタブが見つからないよ。", "I couldn't find that tab.", "해당 탭을 찾지 못했어요."),
    "匹配到多个浏览器窗口，请指定窗口标题或序号。": (
        "ウィンドウがいくつかあるよ。タイトルか番号を教えてね。",
        "I found several windows. Which title or number do you mean?", "창이 여러 개예요. 제목이나 번호를 알려 주세요."),
    "匹配到多个标签页，请指定窗口或标签页序号。": (
        "タブがいくつかあるよ。ウィンドウかタブの番号を教えてね。",
        "I found several tabs. Which window or tab number do you mean?", "탭이 여러 개예요. 창이나 탭 번호를 알려 주세요."),
    "浏览器目标已变化，请重新指定。": (
        "ブラウザーの状態が変わったよ。もう一度指定してね。",
        "The browser changed. Please choose the target again.", "브라우저 상태가 바뀌었어요. 대상을 다시 지정해 주세요."),
    "无法安全读取浏览器控件，请手动操作。": (
        "ブラウザーの操作部を確認できないよ。手動でお願いね。",
        "I couldn't verify the browser controls. Please use them manually.", "브라우저 조작 버튼을 확인할 수 없어요. 직접 조작해 주세요."),
    "无法确认浏览器已切换，请手动操作。": (
        "切り替わったか確認できないよ。手動でお願いね。",
        "I couldn't verify the switch. Please switch manually.", "전환됐는지 확인할 수 없어요. 직접 전환해 주세요."),
    "这是窗口中的最后一个标签页，请明确要求关闭窗口。": (
        "最後のタブだよ。閉じたいなら、ウィンドウを閉じてって言ってね。",
        "That's the last tab. Please ask me to close the window if that's what you want.",
        "마지막 탭이에요. 창까지 닫으려면 창을 닫아 달라고 말씀해 주세요."),
    "无法安全关闭该标签页，请手动操作。": (
        "そのタブは安全に閉じられないよ。手動でお願いね。",
        "I couldn't safely close that tab. Please close it manually.", "탭을 안전하게 닫을 수 없어요. 직접 닫아 주세요."),
    "无法确认浏览器目标，请明确指定窗口或标签页。": (
        "どのウィンドウかタブか、教えてね。", "Please specify a browser window or tab.", "브라우저 창이나 탭을 지정해 주세요."),
    "本次操作已取消。": ("操作を取り消したよ。", "I cancelled that action.", "작업을 취소했어요."),
    "该浏览器目标不可操作。": (
        "そのウィンドウやタブは操作できないよ。", "I can't control that window or tab.", "해당 창이나 탭은 조작할 수 없어요."),
    "请指定从 1 开始的视频序号。": (
        "動画の番号は一番から教えてね。", "Please pick a video number starting at one.", "영상 번호는 1번부터 지정해 주세요."),
    "请切到要操作的浏览器窗口。": (
        "操作したいブラウザーを手前に出してね。", "Please switch to the browser window you want to use.", "원하는 브라우저 창으로 전환해 주세요."),
    "请先打开哔哩哔哩、YouTube 或 niconico 的视频列表。": (
        "まずビリビリか YouTube、ニコニコの動画一覧を開いてね。",
        "Please open a video list on Bilibili, YouTube or Niconico first.",
        "먼저 빌리빌리, YouTube 또는 니코니코의 동영상 목록을 열어 주세요."),
    "当前网页与指定的网站不符。": (
        "今のページは指定されたサイトじゃないよ。", "This page is on a different site.", "현재 페이지가 지정하신 사이트와 달라요."),
    "暂时读不到网页中的视频链接。": (
        "今は動画のリンクを読み取れないよ。", "I can't read the video links right now.", "지금은 영상 링크를 읽을 수 없어요."),
    "当前可见区域没有可确认的视频链接。": (
        "今見えている範囲に動画のリンクが見つからないよ。",
        "I couldn't verify any video links in view.", "현재 화면에서 확인할 수 있는 영상 링크를 찾지 못했어요."),
    "网页内容已变化，请重新指定视频。": (
        "ページが変わったよ。動画をもう一度選んでね。", "The page changed. Please pick the video again.", "페이지가 바뀌었어요. 영상을 다시 골라 주세요."),
    "会话或权限已变化，已停止本次操作。": (
        "セッションか権限が変わったから、操作を止めたよ。",
        "The session or permissions changed, so I stopped.", "세션이나 권한이 바뀌어서 작업을 중단했어요."),
    "键盘控制已在设置中关闭，这次没有输入。请在「联网与桌面工具」中开启「文字输入和快捷键」，并保存工具权限。": (
        "キーボード操作がオフだから、入力してないよ。「ウェブとデスクトップのツール」で「文字入力とショートカット」をオンにして、"
        "「ツールの権限を保存」を押してね。",
        "Keyboard control is off, so I didn't type anything. In “Web and desktop tools”, turn on “Typing and keyboard shortcuts” "
        "and click “Save tool permissions”.",
        "키보드 제어가 꺼져 있어 입력하지 않았어요. ‘웹 및 데스크톱 도구’에서 ‘텍스트 입력 및 단축키’를 켜고 ‘도구 권한 저장’을 눌러 주세요."),
    "请说清要输入的原文和目标窗口，这次没有输入。": (
        "今回は入力してないよ。入力する文をそのまま、入力先のウィンドウと一緒に教えてね。",
        "I didn't type anything. Tell me the exact text and which window to type it in.",
        "이번에는 입력하지 않았어요. 입력할 문구를 그대로 알려 주시고 어느 창에 입력할지도 말씀해 주세요."),
    "要输入到哪里？请在一分钟内告诉我目标窗口，我只会填入文字，不会发送。": (
        "どこに入力する？ 1分以内にウィンドウを教えてね。入力だけで、送信はしないよ。",
        "Where should I type it? Tell me which window to use within the next minute. I'll type it without sending it.",
        "어디에 입력할까요? 1분 안에 입력할 창을 알려 주세요. 입력만 하고 전송하지 않을게요."),
    "请先点一下要输入的网页文本框，地址栏、密码框和搜索栏不能代填。": (
        "まずページの入力欄をクリックしてね。アドレスバーやパスワード欄、検索欄には入力できないよ。",
        "Click the text box on the page first. I can't type in the address bar, password fields or search boxes.",
        "먼저 웹페이지에서 입력할 칸을 클릭해 주세요. 주소 표시줄, 비밀번호 입력란, 검색창에는 입력할 수 없어요."),
    "网页输入框已有内容，未覆盖或发送。": (
        "ページの入力欄にすでに文字があったから、上書きも送信もしてないよ。",
        "The text box on the page already had text in it. I didn't overwrite or send anything.",
        "웹페이지 입력란에 이미 내용이 있어서 덮어쓰거나 전송하지 않았어요."),
    "输入框内已有内容，未覆盖。": (
        "入力欄にすでに文字があったから、上書きしてないよ。",
        "The text box already had text in it. I didn't overwrite it.",
        "입력란에 이미 내용이 있어서 덮어쓰지 않았어요."),
    "没有核实输入结果，请先检查目标输入框。": (
        "入力できたか確認できなかったよ。まず入力先の欄を見てね。",
        "I couldn't verify what was entered. Please check the text box first.",
        "입력 결과를 확인하지 못했어요. 먼저 해당 입력란을 확인해 주세요."),
    "没能确认网页中的文字，请核对输入框，未发送。": (
        "ページの入力内容を確認できなかったよ。送信はしてないから、入力欄を確認してね。",
        "I couldn't verify the text on the page. Please check the text box. I didn't send anything.",
        "웹페이지에 입력된 내용을 확인하지 못했어요. 전송하지 않았으니 입력란을 확인해 주세요."),
    "已填入当前 QQ 聊天框，没有发送。": (
        "今の QQ チャットに入力したよ。送信はしてないよ。",
        "I typed the text in the current QQ chat without sending it.",
        "현재 QQ 채팅창에 입력만 하고 전송하지 않았어요."),
    "请先打开一个 QQ 聊天窗口，确认输入框为空。这次没有发送。": (
        "まず QQ のチャットを開いて、入力欄が空か確認してね。今回は送信してないよ。",
        "Open a QQ chat and make sure the message box is empty. I didn't send anything.",
        "먼저 QQ 채팅창을 열고 입력란이 비어 있는지 확인해 주세요. 이번에는 전송하지 않았어요."),
    "未找到唯一的目标窗口，请打开指定应用并选中要操作的窗口。": (
        "ウィンドウを特定できないよ。アプリを開いて、操作したいウィンドウを選んでね。",
        "I couldn't identify one window. Open the app and select the window you want.",
        "대상 창을 찾지 못했어요. 앱을 열고 원하는 창을 선택해 주세요."),
    "请先选中要回复的聊天，确认收件人后重试。": (
        "返信するチャットを選んで、宛先を確かめてからもう一度お願いね。",
        "Please select the chat and confirm the recipient before trying again.", "대화방을 선택하고 받는 사람을 확인한 뒤 다시 시도해 주세요."),
    "无法核对聊天输入框或当前焦点，未发送。": (
        "入力欄かフォーカスを確認できなかったから、送信してないよ。",
        "I couldn't verify the chat box or focus, so I didn't send anything.", "채팅 입력란이나 포커스를 확인할 수 없어 전송하지 않았어요."),
    "聊天输入框已有草稿，未输入或发送。": (
        "下書きがあったから、入力も送信もしてないよ。",
        "There's a draft in the chat box. I didn't type or send anything.", "이미 초안이 있어 입력하거나 전송하지 않았어요."),
    "未能核对输入的完整内容，未按发送键。": (
        "入力内容を全部確認できなかったから、送信キーは押してないよ。",
        "I couldn't verify all the text, so I didn't press send.", "입력 내용 전체를 확인하지 못해 전송 키를 누르지 않았어요."),
    "无法将指定窗口切到前台，请手动切换后重试。": (
        "そのウィンドウを手前に出せないよ。手動で切り替えてね。",
        "I couldn't bring the window forward. Please switch to it manually and try again.", "창을 앞으로 가져오지 못했어요. 직접 전환한 뒤 다시 시도해 주세요."),
    "请先选中可编辑的普通输入框，避开搜索栏和敏感字段。": (
        "検索欄や機密情報の欄を避けて、普通の入力欄を選んでね。",
        "Select an editable text box. Avoid search boxes and sensitive fields.", "검색창과 민감한 항목을 피해 일반 입력란을 선택해 주세요."),
    "请说出要发送的内容，不能单独按回车发送聊天消息。": (
        "送る内容を教えてね。エンターだけでメッセージは送れないよ。",
        "Tell me what to send. I can't send a chat message by pressing Enter alone.",
        "보낼 내용을 말씀해 주세요. 엔터 키만 눌러서는 메시지를 보낼 수 없어요."),
    "请在普通编辑器或聊天窗口输入，浏览器不支持自动发送。": (
        "普通のエディターかチャットを使ってね。ブラウザーでは自動送信できないよ。",
        "Choose an editor or a chat window. I can't send automatically from a browser.",
        "일반 편집기나 채팅창을 선택해 주세요. 브라우저에서는 자동으로 전송할 수 없어요."),
    "这个窗口不支持该快捷键。": (
        "このウィンドウではそのショートカットを使えないよ。",
        "That shortcut isn't available in this window.", "이 창에서는 해당 단축키를 사용할 수 없어요."),
    "不代输凭据、系统命令、路径或协议链接。": (
        "認証情報やシステムコマンド、パス、プロトコルリンクは入力できないよ。",
        "I can't type credentials, system commands, paths or protocol links.",
        "인증 정보, 시스템 명령, 경로, 프로토콜 링크는 입력할 수 없어요."),
    "文字为空、过长，或包含换行及控制字符。": (
        "短い一行のテキストを指定してね。",
        "Please give me a short, single line of text.", "짧은 한 줄의 텍스트를 알려 주세요."),
    "请用一个标题或序号指定浏览器目标。": (
        "ウィンドウかタブのタイトルまたは番号を一つ教えてね。",
        "Give me one title or number for the window or tab.", "창이나 탭의 제목 또는 번호 하나를 알려 주세요."),
    "请只指定一个浏览器窗口。": (
        "ブラウザーのウィンドウを一つだけ選んでね。",
        "Please pick just one browser window.", "브라우저 창 하나만 선택해 주세요."),
    "另一项桌面操作尚未结束。": (
        "まだ別の操作が終わってないよ。",
        "I'm still finishing another desktop action.", "아직 다른 작업을 마치지 못했어요."),
    "当前窗口不可操作，请先选择普通应用窗口。": (
        "今のウィンドウは操作できないよ。普通のアプリを選んでね。",
        "I can't control this window. Please select a regular app window.", "이 창은 조작할 수 없어요. 일반 앱 창을 선택해 주세요."),
    "只能输入本轮指定的完整原文，未要求发送。": (
        "今回指定された文だけ入力できるよ。送信は頼まれていないよ。",
        "I can only type the exact text you gave me. You didn't ask me to send it.",
        "이번에 지정하신 문구만 입력할 수 있어요. 전송 요청은 없었어요."),
    "本轮没有明确要求发送。": (
        "送信するなら、はっきり頼んでね。", "Please say explicitly if you want me to send it.", "전송을 원하시면 명확히 말씀해 주세요."),
    "操作与本轮指定的目标或内容不符。": (
        "今回指定された相手や内容と一致しないから、操作を止めたよ。",
        "The target or content didn't match your request, so I stopped.",
        "요청하신 대상이나 내용과 일치하지 않아 작업을 중단했어요."),
    "前台窗口或输入焦点已变化，本次操作已取消。": (
        "手前のウィンドウか入力欄が変わったから、操作を止めたよ。",
        "The active window or text box changed, so I stopped.", "활성 창이나 입력란이 바뀌어서 작업을 중단했어요."),
    "桌面操作超时，已停止后续操作。": (
        "操作がタイムアウトしたから、ここで止めたよ。",
        "The action timed out, so I stopped.", "작업 시간이 초과되어 중단했어요."),
    "桌面操作未完成，请检查窗口与本地设置，勿自动重试。": (
        "うまく操作できなかったよ。ウィンドウと設定を確かめてね。",
        "I couldn't complete the action. Check the window and settings before trying again.",
        "작업을 마치지 못했어요. 다시 시도하기 전에 창과 설정을 확인해 주세요."),
}


def desktop_lines(text):
    if match := re.fullmatch(r"已请求打开当前网页的第 ([1-9][0-9]{0,5}) 个视频。", text):
        n = match[1]
        return (f"このページの{n}番目の動画を開くように頼んだよ。",
                f"I asked the browser to open video {n} on this page.", f"이 페이지의 {n}번째 영상을 열도록 요청했어요.")
    if match := re.fullmatch(r"当前可见区域只有 ([1-9][0-9]{0,5}) 个视频，无法打开第 ([1-9][0-9]{0,5}) 个。", text):
        count, n = match.groups()
        return (f"今見えている動画は{count}本だけだから、{n}番目は開けないよ。",
                f"Only {count} {'video is' if count == '1' else 'videos are'} visible. I can't open video {n}.",
                f"현재 보이는 영상은 {count}개뿐이라 {n}번째 영상을 열 수 없어요.")
    return _DESKTOP_LINES.get(text)


def feedback(command, item):
    text = item["text"]
    if command.name == "browser_control" and text == "请按标题或序号指定浏览器目标。":
        text = "请用一个标题或序号指定浏览器目标。"
    if command.name in {"browser_control", "type_text", "press_hotkey", "close_app"} and (lines := desktop_lines(text)):
        return lines[0], text
    if command.name in {"browser_control", "type_text"}:
        if "前台" in text or "焦点" in text:
            return "操作するウィンドウを手前に出して、もう一度お願いね。", "前台窗口或输入焦点已变化，请先选好目标窗口。"
        if "设置中关闭" in text:
            return "この操作は設定でオフになってるよ。", "该功能已在设置中关闭。"
        if text not in {"已输入文字，未按发送键。", "已输入文字并按下指定发送键，请在目标窗口核对。",
                        "可能已输入部分文字，后续操作已停止，请先核对窗口。"}:
            return "結果が確認できないよ。画面を見てみてね。", "我没能确认操作结果，请看一下窗口。"
    if item["type"] == "error":
        # The executor's diagnostic is for the program. Return a matched
        # subtitle and spoken line; never forward the raw lookup message.
        if command.name in {"open_local_path", "open_app"}:
            if "还没搜完" in text:
                return "まだ見つからないにゃ。もう少し探そうか？", "我还没找到喵，要再找找吗？"
            if "没有找到" in text:
                return "その名前では見つからなかったよ。", "我用这个名字没有找到喵。"
            if "请说第几个" in text:
                return "いくつか見つかったよ。何番目がいい？", "我找到了几个，你要第几个呀？"
            if "一个相近" in text:
                return "これかな？", "你说的是这一个吗？"
            if "已变化" in text:
                return "状況が変わったから、開くのをやめたよ。", "刚才的情况已变化，我就先没打开。"
            if "多个应用" in text:
                return "似た名前のアプリがいくつかあるよ。もう少し名前を教えて？", "有几个应用名字很像，能再说几个字吗？"
            return "うまく開けなかったよ。", "这次没能打开喵。"
        translations = (
            ("多个应用", "同じ名前のアプリが複数あるよ。正式名を教えてね。"),
            ("没有找到可直接", "アプリが見つからなかったよ。スタートメニューの名前を教えてね。"),
            ("不支持打开", "このアプリは開けないよ。"),
            ("无法打开", "アプリを起動できなかったよ。"),
            ("请说第几个", "いくつか見つかったよ。何番目がいい？"),
            ("一个相近", "一つ候補が見つかったよ。これなら「一番」と言ってね。"),
            ("多个盘", "同じ名前のフォルダーがあるよ。ドライブ名も教えてね。"),
            ("多个播放", "どのプレーヤーかな？　対象を一つに絞ってね。"),
            ("没有找到匹配", "再生中のプレーヤーが見つからないよ。先に動画を開いてね。"),
            ("没有找到这个本地", "見つからなかったよ。別のキーワードで探してみよう。"),
            ("只支持本机", "その場所やファイルの種類は開けないよ。"),
            ("设置中关闭", "この操作は設定でオフになってるよ。"),
            ("没有可跳转", "この動画では再生位置を変えられないよ。"),
            ("不支持这项", "このプレーヤーはその操作に対応していないよ。"),
            ("没有接受", "プレーヤーが操作を受け付けなかったよ。"),
            ("前台", "操作するウィンドウを手前に出して、もう一度お願いね。"),
            ("输入了部分", "入力が途中で止まったかもしれないよ。確認してね。"),
            ("超时", "応答がないよ。再生状態を確認してね。"),
            ("未响应", "応答がないよ。再生状態を確認してね。"),
            ("已变化", "状態が変わったから、操作を中止したよ。"),
        )
        return next((ja for reason, ja in translations if reason in text), "うまく操作できなかったよ。"), text
    if command.name == "open_app":
        if command.args.get("name", "").casefold() in {"browser", "浏览器", "ブラウザ", "ブラウザー", "브라우저"}:
            return "ブラウザーを起動するように頼んだよ。", "好啦，已经让电脑启动浏览器了。"
        return "うん、アプリを起動するように頼んだよ。", "好啦，已经让电脑启动这个应用了。"
    if command.name == "close_app":
        return "ウィンドウを閉じるように頼んだよ。", text
    if command.name == "open_local_path":
        if "已核对文件夹窗口" in text:
            return "フォルダー、開いたよ。", "文件夹打开啦。"
        if "未确认文件夹窗口" in text:
            return "フォルダーを開くように頼んだけど、まだウィンドウを確認できてないよ。", "我请求打开了这个文件夹，但还没看到对应的窗口。"
        if "文件夹" in text:
            return "見つけたよ。フォルダーを開くね。", "找到了，我来打开这个文件夹。"
        return "ファイルを開くね。", "我来打开这个文件。"
    if command.name == "type_text":
        if "按下指定发送键" in text:
            return "入力して送信キーを押したよ。チャットを確認してね。", text
        return "入力したよ。送信はしてないよ。", text
    if command.name == "press_hotkey":
        return "指定されたキーを押したよ。", text
    if "已经暂停" in text:
        return "もう一時停止してるよ。", text
    if "已经在播放" in text:
        return "もう再生中だよ。", text
    seconds = command.args.get("seconds")
    request = {
        "play": "再生を再開", "pause": "一時停止", "play_pause": "再生の切り替え",
        "prev": "前の項目の再生", "next": "次の項目の再生",
        "seek_forward": f"{seconds}秒の早送り", "seek_backward": f"{seconds}秒の巻き戻し",
        "seek_to": f"{seconds}秒の位置への移動",
    }.get(command.args["action"])
    if request:
        return f"{request}をリクエストしたよ。", text
    action = command.args["action"]
    if action == "mute":
        return "ミュートを切り替えたよ。", "已发送系统静音切换键。"
    count = command.args.get("steps", 2)
    if action == "volume_up":
        return "音量を上げたよ。", f"已发送系统音量增大键 {count} 次。"
    return "音量を下げたよ。", f"已发送系统音量减小键 {count} 次。"
