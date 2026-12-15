"use strict";

// Main-process strings only. The renderer loads its own translations.
const languageNames = { zh: "简体中文", en: "English", ja: "日本語", ko: "한국어" };
const codes = Object.keys(languageNames);
let current = "zh";

function supported(value) {
  return typeof value === "string" && Object.hasOwn(languageNames, value);
}

function initialLanguage(app, saved, installer) {
  if (supported(saved)) return saved;
  if (supported(installer)) return installer;
  let locale;
  try {
    locale = app.getPreferredSystemLanguages?.()?.[0] || app.getLocale?.();
  } catch { /* Electron locale APIs may be unavailable during early startup errors. */ }
  const code = (locale || Intl.DateTimeFormat().resolvedOptions().locale).toLowerCase().split(/[-_]/)[0];
  return supported(code) ? code : "en";
}

function setLanguage(value) {
  if (supported(value)) current = value;
}

// Each row is ordered zh, en, ja, ko. Keep user-entered names outside the catalog.
const strings = {
  name: ["极其猫", "Gemini-chan", "とてもねこ", "Gemini-chan"],
  language: ["界面语言", "Language", "表示言語", "표시 언어"],
  ready: ["已就绪", "Ready", "準備完了", "준비 완료"],
  starting: ["正在唤醒{services}…", "Starting {services}…", "{services} を起動しています…", "{services} 시작 중…"],
  almost: ["马上就好～", "Almost ready…", "もうすぐです…", "거의 다 됐어요…"],
  welcome: ["极其猫来啦～", "Gemini-chan is here!", "とてもねこが来たよ！", "Gemini-chan이 왔어요!"],
  preview: ["极其猫开发版", "Gemini-chan Preview", "とてもねこ 開発版", "Gemini-chan 개발 버전"],
  failed: ["后台服务启动失败", "A background service failed to start.", "バックグラウンドサービスを起動できませんでした。", "백그라운드 서비스를 시작할 수 없어요."],
  timeout: [
    "{service} 启动超时（端口 {port}）", "{service} timed out on port {port}.",
    "{service} の起動がタイムアウトしました（ポート {port}）。", "{service} 시작 시간이 초과됐어요(포트 {port}).",
  ],
  serviceError: [
    "本地服务无法启动。请查看安装目录内的《使用说明》，检查语音运行库和写入权限。",
    "The local service couldn't start. See Guide.en.txt in the installation folder to check the speech runtime and write permissions.",
    "ローカルサービスを起動できません。インストール先の Guide.ja.txt を参照し、音声ランタイムと書き込み権限を確認してください。",
    "로컬 서비스를 시작할 수 없어요. 설치 폴더의 Guide.ko.txt를 참고해 음성 런타임과 쓰기 권한을 확인하세요.",
  ],
  incomplete: [
    "无法读取程序或写入数据。请确认程序完整，并放在可写的本地文件夹中。",
    "The app couldn't read its files or save data. Check that the installation is complete and the local folder is writable.",
    "アプリの読み込みまたはデータの保存ができません。必要なファイルがそろっているか、保存先のローカルフォルダーに書き込めるかを確認してください。",
    "앱 파일을 읽거나 데이터를 저장할 수 없어요. 설치 파일이 모두 있는지, 로컬 폴더에 쓰기 권한이 있는지 확인하세요.",
  ],

  mouse: ["桌宠鼠标交互", "Mouse interaction", "マウス操作", "마우스 조작"],
  modifier: [
    "穿透，按住 Ctrl + Alt 与她互动", "Click through unless Ctrl + Alt is held",
    "Ctrl + Alt を押している間だけクリックを受け付ける", "Ctrl + Alt를 누를 때만 클릭 허용",
  ],
  fullscreen: ["仅全屏时穿透", "Click through in full screen only", "全画面表示中だけクリックを透過", "전체 화면에서만 클릭 통과"],
  through: ["始终穿透", "Always click through", "常にクリックを透過", "항상 클릭 통과"],
  direct: ["直接点立绘互动", "Click the character to interact", "キャラクターを直接クリック", "캐릭터를 직접 클릭"],
  compatibility: [
    "防闪烁兼容显示（下次启动生效）", "Reduce flicker on next launch",
    "ちらつきを抑える（次回起動時から）", "화면 깜박임 줄이기(다음 실행부터 적용)",
  ],
  pin: ["桌宠置顶", "Always on top", "常に手前に表示", "항상 위에 표시"],
  restoreMouse: ["恢复鼠标交互", "Restore mouse interaction", "マウス操作を戻す", "마우스 조작 복원"],
  ignoreMouse: ["强制鼠标穿透", "Force click-through", "クリックを強制的に透過", "강제로 클릭 통과"],
  toggleInput: ["显示 / 隐藏打字框", "Show or hide text box", "入力欄の表示を切り替える", "입력창 표시 전환"],
  togglePill: ["显示 / 隐藏悬浮胶囊", "Show or hide floating controls", "フローティングバーの表示を切り替える", "플로팅 바 표시 전환"],
  panel: ["打开控制台", "Open control panel", "コントロールパネルを開く", "제어판 열기"],
  cancel: ["停止本轮回复", "Stop reply", "返答を止める", "답변 중지"],
  reset: ["重置猫猫位置", "Reset character position", "キャラクターの位置をリセット", "캐릭터 위치 초기화"],
  reload: ["重新加载界面", "Reload interface", "画面を再読み込み", "화면 새로고침"],
  devTools: ["开发者工具 (DevTools)", "Developer tools", "開発者ツール", "개발자 도구"],
  quit: ["退出极其猫", "Quit Gemini-chan", "とてもねこを終了", "Gemini-chan 종료"],
  hideInput: ["收起打字框", "Hide text box", "入力欄を閉じる", "입력창 닫기"],
  showInput: ["打开打字框", "Open text box", "入力欄を開く", "입력창 열기"],
  stopWatch: ["停止看屏", "Stop screen sharing", "画面共有を停止", "화면 공유 중지"],
  startWatch: ["开始观看屏幕", "Share screen", "画面共有を開始", "화면 공유 시작"],
  mute: ["关闭麦克风", "Turn off microphone", "マイクをオフにする", "마이크 끄기"],
  unmute: ["开启麦克风", "Turn on microphone", "マイクをオンにする", "마이크 켜기"],
  stopPeek: ["关闭平时偶尔偷看", "Disable occasional screen checks", "ときどき画面を見る機能をオフにする", "가끔 화면 보기 끄기"],
  startPeek: ["开启平时偶尔偷看", "Allow occasional screen checks", "ときどき画面を見る機能をオンにする", "가끔 화면 보기 켜기"],
  hidePill: ["隐藏悬浮胶囊", "Hide floating controls", "フローティングバーを隠す", "플로팅 바 숨기기"],
  showPill: ["显示悬浮胶囊", "Show floating controls", "フローティングバーを表示", "플로팅 바 표시"],
  modelFolder: ["选择 Live2D 模型文件夹", "Select a Live2D model folder", "Live2D モデルのフォルダーを選択", "Live2D 모델 폴더 선택"],
  modelFile: ["导入 Live2D 立绘", "Import a Live2D model", "Live2D モデルを読み込む", "Live2D 모델 가져오기"],
  modelFilter: ["Live2D 模型清单或压缩包", "Live2D model manifest or ZIP archive", "Live2D モデル定義または ZIP ファイル", "Live2D 모델 정의 파일 또는 ZIP 파일"],
  chooseFolder: ["选择文件夹", "Select folder", "フォルダーを選択", "폴더 선택"],
  importFile: ["导入", "Import", "読み込む", "가져오기"],

  agyConnecting: ["正在连接本机 Antigravity…", "Connecting to Antigravity…", "Antigravity に接続しています…", "Antigravity 연결 중…"],
  agyWaiting: ["正在等待 Antigravity 回复…", "Waiting for Antigravity…", "Antigravity の返答を待っています…", "Antigravity 답변 대기 중…"],
  agyDone: ["回复完成", "Reply complete", "返答が完了しました", "답변 완료"],
  agyFolder: ["无法创建独立的临时会话目录。", "Couldn't create a temporary folder for this session.", "セッション用の一時フォルダーを作成できません。", "세션용 임시 폴더를 만들 수 없어요."],
  CLOSED: ["会话已关闭。", "This session has ended.", "セッションは終了しました。", "세션이 종료됐어요."],
  CANCELLED: ["已取消本轮对话。", "Reply cancelled.", "返答をキャンセルしました。", "답변을 취소했어요."],
  BUSY: ["请等待本轮回复结束，或先取消本轮。", "Wait for this reply or cancel it first.", "返答を待つか、先にキャンセルしてください。", "답변을 기다리거나 먼저 취소하세요."],
  INPUT: ["请输入非空文本，最多 32768 个字符。", "Enter a message of up to 32,768 characters.", "32,768 文字以内でメッセージを入力してください。", "메시지를 32,768자 이내로 입력하세요."],
  DIRECTORY: ["需要独立的绝对路径作为会话目录。", "Use an absolute path for the session folder.", "セッション専用フォルダーの絶対パスを指定してください。", "세션 전용 폴더의 절대 경로를 지정하세요."],
  START: ["无法启动 Antigravity，请检查官方 agy CLI 安装。", "Couldn't start Antigravity. Check the official agy CLI installation.", "Antigravity を起動できません。公式の agy CLI がインストールされているか確認してください。", "Antigravity를 시작할 수 없어요. 공식 agy CLI 설치를 확인하세요."],
  AUTH: ["请先在官方 agy CLI 中完成登录，再重新发送。", "Sign in through the official agy CLI, then send again.", "公式の agy CLI でログインしてから、もう一度送信してください。", "공식 agy CLI에서 로그인한 뒤 다시 보내세요."],
  PROTOCOL: ["Antigravity 返回了无法识别的 ACP 数据。", "Antigravity returned invalid ACP data.", "Antigravity の ACP データを読み取れません。", "Antigravity의 ACP 데이터를 읽을 수 없어요."],
  EXIT: ["Antigravity 连接已断开，请手动重新发送。", "Antigravity disconnected. Please send again.", "Antigravity との接続が切れました。もう一度送信してください。", "Antigravity 연결이 끊겼어요. 다시 보내세요."],
  TIMEOUT: ["等待 Antigravity 超时，会话已断开。", "Antigravity timed out. The session has ended.", "Antigravity の応答がなく、接続がタイムアウトしました。", "Antigravity 응답 시간이 초과돼 연결이 끊겼어요."],
  FAILED: ["Antigravity 未完成本轮对话，请检查官方 CLI 状态。", "Antigravity couldn't finish this reply. Check the official CLI.", "Antigravity が返答を完了できませんでした。公式 CLI の状態を確認してください。", "Antigravity가 답변을 마치지 못했어요. 공식 CLI 상태를 확인하세요."],
};

function t(key, values = {}) {
  return strings[key][codes.indexOf(current)].replace(/\{(\w+)\}/g, (_, name) => values[name]);
}

module.exports = { initialLanguage, languageNames, supported, setLanguage, language: () => current, t };
