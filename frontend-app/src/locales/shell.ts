export default {
  "麦克风未能启动，请检查输入设备和系统麦克风权限。": ["Couldn’t start the microphone. Check your input device and microphone permissions.", "マイクを起動できません。入力デバイスとマイクのアクセス許可を確認してください。", "마이크를 켤 수 없어요. 입력 장치와 마이크 권한을 확인하세요."],
  "本地语音识别还在准备，请稍后再试。": ["Local speech recognition is starting. Try again in a moment.", "音声認識を準備しています。少し待ってからお試しください。", "PC에서 음성 인식을 준비 중이에요. 잠시 후 다시 시도하세요."],
  "声纹只能在本机登记，请检查连接后重试。": ["Voiceprints can only be registered on this PC. Check the connection and try again.", "声紋はこのパソコンでのみ登録できます。接続を確認して再試行してください。", "이 PC에서만 성문을 등록할 수 있어요. 연결을 확인하고 다시 시도하세요."],
  "正在等待本地语音识别就绪，仍可打字。": ["Speech recognition is starting. You can still type.", "音声認識を準備中です。文字での入力はできます。", "음성 인식을 준비하고 있어요. 지금은 글로 대화할 수 있어요."],
  "本地语音识别不可用，仍可打字。请安装 Microsoft Visual C++ x64 运行库后重启极其猫。": ["Speech recognition is unavailable. You can still type. Install Microsoft Visual C++ x64 Runtime and restart Gemini-chan.", "音声認識が使えません。文字での入力はできます。Microsoft Visual C++ x64 ランタイムをインストールし、とてもねこを再起動してください。", "음성 인식을 사용할 수 없어요. 글로 대화할 수 있어요. Microsoft Visual C++ x64 런타임을 설치한 후 Gemini-chan을 다시 시작하세요."],
  "本地语音识别文件不完整，仍可打字。请重新完整解压下载包后重启极其猫。": ["Some speech files are missing. You can still type. Reinstall the complete package and restart Gemini-chan.", "音声認識ファイルが不足しています。文字での入力はできます。再インストールして、とてもねこを再起動してください。", "음성 인식 파일이 누락되었어요. 글로 대화할 수 있어요. 전체 패키지를 다시 설치한 후 Gemini-chan을 다시 시작하세요."],
  "本地语音识别已就绪": ["Local speech recognition is ready", "音声認識の準備ができました", "로컬 음성 인식 준비 완료"],
  "本次由 Grok Voice 3.0 识别": [
    "Grok Voice 3.0 transcribed this message",
    "今回は Grok Voice 3.0 で音声を認識しました",
    "이번 음성은 Grok Voice 3.0으로 인식했어요"
  ],
  "Grok Voice 3.0 未完成识别，本次改用本机识别": [
    "Grok Voice 3.0 couldn’t finish transcribing. Switched to local recognition for this message.",
    "Grok Voice 3.0 で認識できなかったため、今回は端末での音声認識に切り替えました",
    "Grok Voice 3.0이 음성 인식을 마치지 못해 이번에는 기기에서 인식해요"
  ],
  "Grok Voice 3.0 授权失败，本次改用本机识别": [
    "Grok Voice 3.0 denied access. Switched to local recognition for this message.",
    "Grok Voice 3.0 の認証に失敗したため、今回は端末での音声認識に切り替えました",
    "Grok Voice 3.0 인증에 실패해 이번에는 기기에서 인식해요"
  ],
  "Grok Voice 3.0 响应超时，本次改用本机识别": [
    "Grok Voice 3.0 timed out. Switched to local recognition for this message.",
    "Grok Voice 3.0 がタイムアウトしたため、今回は端末での音声認識に切り替えました",
    "Grok Voice 3.0 응답 시간이 초과돼 이번에는 기기에서 인식해요"
  ],
  "Grok Voice 3.0 暂时不可用，本次改用本机识别": [
    "Grok Voice 3.0 is unavailable. Switched to local recognition for this message.",
    "Grok Voice 3.0 を利用できないため、今回は端末での音声認識に切り替えました",
    "Grok Voice 3.0을 잠시 사용할 수 없어 이번에는 기기에서 인식해요"
  ],
  "已加载本机声纹": ["Voiceprint loaded", "登録済みの声紋を読み込みました", "저장한 성문을 불러왔어요"],
  "未登记声纹，普通麦克风模式": ["No voiceprint. The mic accepts all speakers.", "声紋未登録のため、話者を区別しません", "등록된 성문이 없어 말하는 사람을 구별하지 않아요"],
  "正在登记声纹": ["Registering your voiceprint…", "声紋を登録中…", "성문 등록 중…"],
  "声纹无法核验，已忽略": ["Skipped audio because the speaker could not be verified", "声紋を照合できなかったため、音声をスキップしました", "성문을 확인할 수 없어 건너뛰었어요"],
  "已识别为本人": ["Voice matched", "本人の声と判定", "본인으로 확인했어요"],
  "未匹配本人声纹": ["Voice did not match", "声紋が一致しません", "성문이 일치하지 않아요"],
  "桌面外放，已忽略": ["Skipped speaker playback", "パソコンの再生音を除外しました", "PC에서 재생 중인 소리를 건너뛰었어요"],
  "桌宠回声，已忽略": ["Skipped the companion’s own voice", "自分の声の反響を除外しました", "캐릭터의 목소리가 다시 들어와 건너뛰었어요"],
  "{0} · 相似度 {1} / 阈值 {2}": ["{0} · Similarity {1} / threshold {2}", "{0} · 類似度 {1} / しきい値 {2}", "{0} · 유사도 {1} / 기준값 {2}"],
  "控制台渲染出错": ["The console couldn’t load", "コントロールパネルを表示できません", "제어판을 표시할 수 없어요"],
  "关闭面板": ["Close panel", "パネルを閉じる", "패널 닫기"],
  "想聊天？右键点我，或从托盘打开控制台，在「设置 & API」里重新连接模型。": ["Want to chat? Right-click me or use the tray icon to open the control panel, then reconnect your model in Settings & API.", "お話しする？私を右クリックするか、通知領域のアイコンからコントロールパネルを開いて、「設定 & API」でモデルをつなぎ直してね。", "대화할까요? 저를 우클릭하거나 트레이 아이콘으로 제어판을 열고 「설정 및 API」에서 모델을 다시 연결해 주세요."],
  "没有及时收到画面，已取消看屏。": ["Screen sharing timed out and was cancelled.", "映像が届かなかったため、画面共有を中止しました。", "화면을 받지 못해 공유를 취소했어요."],
  "没能开启看屏，请检查显示器连接或屏幕捕获权限。": ["Couldn’t start sharing. Check the display and screen capture permission.", "画面共有を開始できません。ディスプレイの接続と画面収録の権限を確認してください。", "화면을 공유할 수 없어요. 모니터 연결과 화면 캡처 권한을 확인하세요."],
  "没能取得画面，已停止看屏，请检查捕获状态。": ["No screen image received. Sharing stopped. Check screen capture.", "映像が届かないため、共有を停止しました。画面収録の状態を確認してください。", "화면을 받지 못해 공유를 중지했어요. 캡처 상태를 확인하세요."],
  "已停止发送画面，尚未确认采集轨道关闭。": ["Screen transmission stopped. Capture may still be active.", "映像の送信を停止しました。画面収録の終了はまだ確認できていません。", "화면 전송을 중지했어요. 캡처가 종료됐는지는 아직 확인하지 못했어요."],
  "操作中断，请检查结果。": ["Action interrupted. Check the result.", "操作が中断されました。結果を確認してください。", "작업이 중단됐어요. 결과를 확인하세요."],
  "换装失败，请稍后再试。": ["Couldn’t change outfits. Try again later.", "着替えられませんでした。少し待ってからお試しください。", "의상을 바꾸지 못했어요. 잠시 후 다시 시도하세요."],
  "这套立绘的模型或贴图不完整，请检查立绘文件后重试。": [
    "This outfit is missing model data or textures. Check its files and try again.",
    "モデルまたはテクスチャが不足しています。衣装のファイルを確認してから、もう一度お試しください。",
    "이 의상에 필요한 모델이나 텍스처가 누락됐어요. 의상 파일을 확인한 후 다시 시도하세요.",
  ],
  "当前角色没有这套立绘，请重新打开衣橱。": [
    "This character doesn’t have that outfit. Reopen the wardrobe to see what’s available.",
    "今のキャラクターはこの衣装を持っていません。衣装一覧を開き直してください。",
    "현재 캐릭터에게 이 의상이 없어요. 옷장을 다시 열어 확인하세요.",
  ],
  "角色已切换，请重新打开菜单选择立绘。": [
    "The active character changed. Reopen the menu and choose an outfit.",
    "キャラクターが切り替わりました。メニューを開き直して衣装を選んでください。",
    "캐릭터가 바뀌었어요. 메뉴를 다시 열고 의상을 선택하세요.",
  ],
  "没能保存换装，已保留原来的立绘。请检查安装目录是否可写，稍后再试。": [
    "Couldn’t save the change. Your previous outfit is still on. Check write access to the installation folder and try again.",
    "変更を保存できなかったため、元の衣装のままです。インストール先に書き込めるか確認してから、もう一度お試しください。",
    "변경 사항을 저장하지 못해 원래 의상을 유지했어요. 설치 폴더의 쓰기 권한을 확인한 후 다시 시도하세요.",
  ],
  "可以打字聊天了。右键点我，或从托盘打开控制台。": ["You can type now. Right-click me or use the tray icon to open the control panel.", "文字で話しかけてね。私を右クリックするか、通知領域のアイコンからコントロールパネルを開いてね。", "이제 글로 대화할 수 있어요. 저를 우클릭하거나 트레이 아이콘으로 제어판을 열어 보세요."],
  "试着问我「现在几点了？」。想接入模型，从托盘打开控制台，选「设置 & API」。": ["Try asking “What time is it?” To connect a model, open the console from the tray and choose Settings & API.", "「今何時？」と聞いてみてね。モデルをつなぐには、トレイのコントロールパネルで「設定 & API」を開いてね。", "“지금 몇 시야?”라고 물어보세요. 모델을 연결하려면 트레이의 제어판에서 설정 및 API를 선택하세요."],
  "她用什么语言回复": ["Reply language", "返事の言語", "답변 언어"],
  "当前角色的回复语言": ["Reply language for this character", "このキャラの返事の言語", "현재 캐릭터의 답변 언어"],
  "主语言": ["Main language", "メインの言語", "기본 언어"],
  "第一行": ["First line", "1行目", "첫째 줄"],
  "第二行": ["Second line", "2行目", "둘째 줄"],
  "恢复角色默认": ["Restore character defaults", "キャラの初期設定に戻す", "캐릭터 기본값으로 복원"],
  "默认显示中文翻译和日语原文。多语言声线优先读日语。": [
    "By default, the Chinese translation appears above the Japanese original. Multilingual voices read the Japanese line.",
    "初期設定では、日本語の原文の上に中国語訳を表示します。多言語対応の声では日本語の読み上げを優先します。",
    "기본 설정은 일본어 원문 위에 중국어 번역을 표시해요. 다국어 음성은 일본어를 우선해요."
  ],
  "第二行翻译": ["Translation", "2行目の翻訳", "둘째 줄 번역"],
  "不翻译": ["Off", "翻訳なし", "번역 안 함"],
  "互换两种语言": ["Swap languages", "言語を入れ替える", "언어 순서 바꾸기"],
  "她会朗读与声线匹配的那一行。多语言声线优先读第一行。": [
    "She reads the line that matches her voice. Multilingual voices read the first line when supported.",
    "声に合う言語の行を読み上げます。複数の言語に対応する声では、1行目を優先します。",
    "선택한 음성이 지원하는 언어로 된 줄을 읽어요. 다국어 음성은 첫째 줄을 우선해요."
  ],
  "在「声线」选择支持主语言的音色。想看双语字幕，可为第二行选择翻译语言。": [
    "Choose a voice that supports the main language under Voice. To see a second line of subtitles, select a translation language.",
    "「音声」でメインの言語に対応する声を選んでください。2言語で字幕を表示するには、2行目の翻訳言語を選びます。",
    "음성 설정에서 기본 언어를 지원하는 목소리를 고르세요. 두 언어로 자막을 보려면 둘째 줄의 번역 언어를 선택하세요."
  ],
  "角色已切换，已重新读取回复语言。": [
    "Character changed. The new character’s language settings are shown.",
    "キャラが切り替わったので、返事の言語を読み込み直しました。",
    "캐릭터가 바뀌어 새 캐릭터의 답변 언어를 불러왔어요."
  ],
  "无法确认回复语言，请检查本机连接。": ["Couldn’t confirm the reply language. Check the connection to the local service.", "返事の言語を確認できません。ローカル接続を確認してください。", "답변 언어를 확인하지 못했어요. 로컬 연결을 확인하세요."],
  "重新读取": ["Reload", "再読み込み", "다시 불러오기"],
  "从下一轮对话起生效。": ["Applies from the next message.", "次の会話から反映されます。", "다음 대화부터 적용돼요."],
  "正在查找应用…": ["Finding the app…", "アプリを検索中…", "앱 찾는 중…"],
  "正在检查网址…": ["Checking the URL…", "URL を確認中…", "주소 확인 중…"],
  "正在准备搜索…": ["Preparing a search…", "検索を準備中…", "검색 준비 중…"],
  "正在核对确认…": ["Checking approval…", "確認内容を照合中…", "승인 확인 중…"],
  "正在取消…": ["Cancelling…", "キャンセル中…", "취소 중…"],
  "正在画图…": ["Drawing…", "絵を描いています…", "그리는 중…"],
  "正在找上一张图…": ["Looking for the last picture…", "前の画像を検索中…", "이전 그림 찾는 중…"],
  "正在设置提醒…": ["Setting a reminder…", "リマインダーを設定中…", "알림 설정 중…"],
  "正在查看提醒…": ["Checking reminders…", "リマインダーを確認中…", "알림 확인 중…"],
  "正在取消提醒…": ["Cancelling the reminder…", "リマインダーを解除中…", "알림 취소 중…"],
  "操作未完成，请稍后重试。": ["Couldn’t finish. Please try again later.", "操作できませんでした。しばらくしてからお試しください。", "작업을 완료하지 못했어요. 잠시 후 다시 시도하세요."],
} satisfies Record<string, [string, string, string]>;
