Unicode true
RequestExecutionLevel user
ManifestDPIAware true
Name "$(Product)"
OutFile "@OUTPUT@"
; Each copy stores its memories beside the executable. Use a local per-user
; program folder even when setup was launched in Downloads or from a USB drive.
!define PROGRAM_HOME "$LOCALAPPDATA\Programs\Jikimao"
!define SHORT_HOME "$LOCALAPPDATA\Jikimao"
!define RELEASE_NAME "@VERSION@@DIRSUFFIX@"
; build.py limits relative package paths to 166 characters.
!define MAX_INSTALL_DIR 90
InstallDir "${PROGRAM_HOME}\${RELEASE_NAME}"
BrandingText "$(Product)    @VERSION@    Windows x64"
; The expanded offline voices take the installation over 2 GiB. Store
; individual compressed blocks so offsets refer to the compressed stream.
SetCompressor zlib
CRCCheck force
ShowInstDetails nevershow
XPStyle on
VIProductVersion "@VERSION@.0"

!include "MUI2.nsh"
!include "x64.nsh"
!include "nsDialogs.nsh"
!include "StrFunc.nsh"
${StrStr}
Var MicCheck
Var MicChoice
Var ShortcutCheck
Var ShortcutChoice
Var ShortcutName
!define MUI_ICON "@ICON@"
!define MUI_ABORTWARNING
!define MUI_LANGDLL_ALLLANGUAGES
!define MUI_LANGDLL_WINDOWTITLE "$(LanguageTitle)"
!define MUI_LANGDLL_INFO "$(LanguageQuestion)"
!define MUI_PAGE_HEADER_TEXT "$(FolderTitle)"
!define MUI_PAGE_HEADER_SUBTEXT "$(FolderSubtitle)"
!define MUI_DIRECTORYPAGE_TEXT_TOP "$(Variant)$\r$\n$\r$\n$(FolderHint)"
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE checkFolder
!insertmacro MUI_PAGE_DIRECTORY
Page custom preferences readPreferences
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_TITLE "$(FinishTitle)"
!define MUI_FINISHPAGE_TEXT "$(FinishText)"
!define MUI_FINISHPAGE_TEXT_LARGE
!define MUI_FINISHPAGE_RUN "$INSTDIR\极其猫.exe"
!define MUI_FINISHPAGE_RUN_TEXT "$(LaunchNow)"
!define MUI_FINISHPAGE_SHOWREADME "$INSTDIR"
!define MUI_FINISHPAGE_SHOWREADME_TEXT "$(ShowFolder)"
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"
!insertmacro MUI_LANGUAGE "Japanese"
!insertmacro MUI_LANGUAGE "Korean"
!insertmacro MUI_RESERVEFILE_LANGDLL

!macro VersionInfo lang product description notice
  VIAddVersionKey /LANG=${lang} ProductName "${product}"
  VIAddVersionKey /LANG=${lang} FileDescription "${description}"
  VIAddVersionKey /LANG=${lang} ProductVersion "@VERSION@.0"
  VIAddVersionKey /LANG=${lang} FileVersion "@VERSION@.0"
  VIAddVersionKey /LANG=${lang} LegalCopyright "${notice}"
!macroend
!insertmacro VersionInfo ${LANG_SIMPCHINESE} "极其猫" "极其猫 · Windows 安装程序" "极其猫 · 详见 notices"
!insertmacro VersionInfo ${LANG_ENGLISH} "Gemini-chan" "Gemini-chan for Windows Setup" "Gemini-chan · see notices"
!insertmacro VersionInfo ${LANG_JAPANESE} "とてもねこ" "とてもねこ Windows 版セットアップ" "とてもねこ · notices を参照"
!insertmacro VersionInfo ${LANG_KOREAN} "Gemini-chan" "Windows용 Gemini-chan 설치 프로그램" "Gemini-chan · notices 참조"

!macro Text key zh en ja ko
  LangString ${key} ${LANG_SIMPCHINESE} "${zh}"
  LangString ${key} ${LANG_ENGLISH} "${en}"
  LangString ${key} ${LANG_JAPANESE} "${ja}"
  LangString ${key} ${LANG_KOREAN} "${ko}"
!macroend
!insertmacro Text Product "极其猫" "Gemini-chan" "とてもねこ" "Gemini-chan"
!insertmacro Text Locale "zh" "en" "ja" "ko"
!insertmacro Text LanguageTitle "极其猫 · 语言" "Gemini-chan · Language" "とてもねこ · 言語" "Gemini-chan · 언어"
!insertmacro Text LanguageQuestion \
    "请选择界面和默认字幕的语言。" \
    "Choose the interface and default subtitle language." \
    "画面表示と初期字幕の言語を選んでください。" \
    "화면과 기본 자막에 사용할 언어를 선택하세요."
!insertmacro Text FolderTitle "把极其猫装到哪里？" "Where should Gemini-chan be installed?" "とてもねこのインストール先" "Gemini-chan 설치 위치"
!insertmacro Text FolderSubtitle \
    "保留默认位置即可，也可以点「浏览」换个文件夹。" \
    "Keep the suggested folder or click Browse to choose another." \
    "このまま進むか、「参照」から別のフォルダーを選んでください。" \
    "기본 위치를 사용하거나 찾아보기를 눌러 다른 폴더를 선택하세요."
!if "@DIRSUFFIX@" == ""
  !insertmacro Text Variant \
      "@VARIANT@" \
      "Gemini-chan is a desktop companion who remembers your chats. You can set up her personality later." \
      "とてもねこは会話を覚えてくれるデスクトップの相棒です。性格はあとからでも設定できます。" \
      "Gemini-chan은 대화를 기억하는 데스크톱 친구예요. 캐릭터의 성격은 나중에 설정해도 돼요."
  !insertmacro Text Sharing "分享时只发送原安装包。" " Share only the original installer." "共有するのは元のインストーラーだけにしてください。" " 원본 설치 파일만 공유하세요."
!else
  !insertmacro Text Variant \
      "@VARIANT@" \
      "This personal build includes two character models for private use. Do not upload or share it." \
      "個人版には私的利用向けのモデルが 2 点含まれています。アップロードや再配布はしないでください。" \
      "개인용 버전에는 개인 사용을 위한 모델 두 개가 들어 있습니다. 업로드하거나 공유하지 마세요."
  !insertmacro Text Sharing "请妥善保管备份。" " Keep backups private." "バックアップはご自身で保管してください。" " 백업은 안전하게 보관하세요."
!endif
!insertmacro Text FolderHint \
    "请选择可写的空文件夹。聊天、设置和日记保存在这里，不会自动迁移。升级时请保留旧目录。$(Sharing)" \
    "Choose a writable, empty folder. Chats, settings and diaries stay in each version’s folder. Keep your old folder when updating.$(Sharing)" \
    "書き込める空のフォルダーを選んでください。会話や設定、日記は自動で移行されません。更新時は古いフォルダーを残してください。$(Sharing)" \
    "쓰기가 가능한 빈 폴더를 선택하세요. 대화, 설정, 일기는 자동으로 이전되지 않아요. 업데이트할 때 기존 폴더를 보관하세요.$(Sharing)"
!insertmacro Text OptionsTitle "启动选项" "Startup options" "起動オプション" "시작 옵션"
!insertmacro Text OptionsHint \
    "首次启动时，可以设置声纹、连接模型和设定角色。" \
    "On first launch, you can set up your voiceprint, model and character." \
    "初回起動時に、声紋やモデル、キャラクターを設定できます。" \
    "처음 실행할 때 내 목소리를 등록하고 모델과 캐릭터를 설정할 수 있어요."
!insertmacro Text ShortcutLabel \
    "创建桌面快捷方式「$ShortcutName」" \
    "Create a desktop shortcut named $ShortcutName" \
    "デスクトップに「$ShortcutName」のショートカットを作成する" \
    "바탕 화면에 ‘$ShortcutName’ 바로 가기 만들기"
!insertmacro Text ShortcutHint \
    "原来的快捷方式会保留。重名时，新的快捷方式会加上编号。" \
    "Existing shortcuts stay in place. A number is added to the new name if needed." \
    "既存のショートカットは残し、同名の場合は新しい方に番号を付けます。" \
    "기존 바로 가기는 유지하고 이름이 같으면 새 바로 가기에 번호를 붙입니다."
!insertmacro Text MicLabel \
    "每次启动时自动打开麦克风" \
    "Turn on the microphone at startup" \
    "起動時にマイクを自動でオンにする" \
    "시작할 때 마이크 자동으로 켜기"
!insertmacro Text MicHint \
    "默认关闭。不登记声纹也能开麦，以后可在设置中补录。声纹只在本机处理。语音聊天时，部分模型会收到录音。" \
    "Off by default. You can use the mic without a voiceprint and enroll later in Settings. Voiceprints stay on this device. Some chat models receive audio." \
    "初期設定はオフです。声紋なしでもマイクを使えます。声紋はあとで設定から登録でき、端末内でのみ処理されます。音声チャットではモデルによって音声も送信されます。" \
    "기본값은 꺼짐입니다. 목소리 등록은 선택 사항이며 나중에 설정에서 할 수 있어요. 등록 정보는 이 기기에만 저장됩니다. 일부 채팅 모델에는 음성도 전송됩니다."
!insertmacro Text PrivacyHint \
    "你选择的服务会收到对话和相关记忆。开启看屏后，还可能收到屏幕画面。请留意服务商的隐私政策和费用。" \
    "Your service receives chats and relevant memories. If you share your screen, it may receive images too. Check its privacy policy and fees." \
    "選んだサービスに会話と関連する記憶が送信されます。画面共有時には画像も送られる場合があります。料金やプライバシーポリシーをご確認ください。" \
    "선택한 서비스에 대화와 관련 기억이 전송됩니다. 화면을 공유하면 화면 이미지도 전송될 수 있어요. 서비스의 개인정보 처리방침과 요금을 확인하세요."
!insertmacro Text FinishTitle "极其猫准备好了" "Gemini-chan is ready" "とてもねこの準備ができました" "Gemini-chan 설치 완료"
!insertmacro Text FinishText \
    "可连接 API 或本机模型，也可以先跳过，问她「现在几点了？」。称呼留空时默认为「ご主人様」。$\r$\n$\r$\n下次双击「极其猫.exe」启动，可从系统托盘修改设置。" \
    "Connect an API or local model, or skip setup and ask for the time. The default greeting uses ご主人様.$\r$\n$\r$\nOpen 极其猫.exe to start again. Settings are in the system tray." \
    "API やローカルモデルを設定できます。スキップして時刻を聞くこともできます。呼び方の初期値は「ご主人様」です。$\r$\n$\r$\n次回は「极其猫.exe」から起動できます。設定は通知領域から開けます。" \
    "API나 로컬 모델을 연결하거나, 일단 건너뛰고 시간을 물어보세요. 기본 호칭은 ‘ご主人様’입니다.$\r$\n$\r$\n다음에는 ‘极其猫.exe’를 실행하세요. 설정은 시스템 트레이에서 열 수 있어요."
!insertmacro Text LaunchNow "启动极其猫，打开设置向导" "Launch Gemini-chan and open setup" "とてもねこを起動して初期設定を開く" "Gemini-chan을 실행하고 설정 시작하기"
!insertmacro Text ShowFolder "打开安装文件夹" "Open the install folder" "インストール先を開く" "설치 폴더 열기"
!insertmacro Text WrongPlatform "此版本需要 64 位 Windows。" "This version requires 64-bit Windows." "このバージョンには 64 ビット版 Windows が必要です。" "이 버전은 64비트 Windows에서만 실행됩니다."
!insertmacro Text PathTooLong \
    "请选一个较短的安装路径，避免解压时超过 Windows 的路径限制。" \
    "Choose a shorter folder path so extracted files stay within the Windows path limit." \
    "展開時に Windows の制限を超えないよう、もっと短いパスを選んでください。" \
    "파일을 풀 때 Windows 경로 길이 제한을 넘지 않도록 더 짧은 경로를 선택하세요."
!insertmacro Text FolderInUse \
    "这个文件夹已经有内容。请换一个空文件夹，原来的文件会保留。" \
    "This folder already contains files. Choose an empty folder. Your existing files will be kept." \
    "このフォルダーは空ではありません。別の空のフォルダーを選んでください。既存のファイルは保持されます。" \
    "이 폴더에 파일이 있습니다. 빈 폴더를 선택하세요. 기존 파일은 그대로 유지됩니다."
!insertmacro Text NotWritable \
    "无法写入此位置。请点「浏览」，换到你能创建文件的本地文件夹。" \
    "Cannot write here. Click Browse and choose a local folder where you can create files." \
    "ここには書き込めません。「参照」からファイルを作成できるローカルフォルダーを選んでください。" \
    "여기에 쓸 수 없습니다. 찾아보기를 눌러 파일을 만들 수 있는 로컬 폴더를 선택하세요."
!insertmacro Text NoShortcut \
    "桌面快捷方式未创建。以后请从安装文件夹打开「极其猫.exe」。" \
    "The desktop shortcut could not be created. Open 极其猫.exe in the install folder to start the app." \
    "ショートカットを作成できませんでした。インストール先の「极其猫.exe」から起動してください。" \
    "바탕 화면에 바로 가기를 만들지 못했습니다. 설치 폴더의 ‘极其猫.exe’를 실행하세요."
!insertmacro Text LanguageNotSaved \
    "未能保存所选语言。启动后可在设置里更改。" \
    "Could not save your language. You can change it in Settings after launch." \
    "言語を保存できませんでした。起動後に設定から変更できます。" \
    "선택한 언어를 저장하지 못했습니다. 실행 후 설정에서 변경할 수 있어요."

Function preferences
  !insertmacro MUI_HEADER_TEXT "$(OptionsTitle)" "$(OptionsHint)"
  nsDialogs::Create 1018
  Pop $0
  StrCmp $0 error 0 +2
  Abort
  ${NSD_CreateCheckbox} 0 2u 100% 16u "$(ShortcutLabel)"
  Pop $ShortcutCheck
  ${NSD_SetState} $ShortcutCheck $ShortcutChoice
  ${NSD_CreateLabel} 11u 21u 95% 20u "$(ShortcutHint)"
  Pop $0
  ${NSD_CreateCheckbox} 0 44u 100% 16u "$(MicLabel)"
  Pop $MicCheck
  ${NSD_SetState} $MicCheck $MicChoice
  ${NSD_CreateLabel} 11u 64u 95% 40u "$(MicHint)"
  Pop $0
  ${NSD_CreateLabel} 0 108u 100% 38u "$(PrivacyHint)"
  Pop $0
  nsDialogs::Show
FunctionEnd

Function readPreferences
  ${NSD_GetState} $MicCheck $MicChoice
  ${NSD_GetState} $ShortcutCheck $ShortcutChoice
FunctionEnd

; An earlier trip through the directory page can leave an empty folder
; after cancellation. Use the same emptiness check here and before extraction.
Function inspectFolder
  StrCpy $R0 "unavailable"
  ClearErrors
  FindFirst $R1 $R2 "$INSTDIR\*"
  IfErrors finish
  StrCpy $R0 "empty"
  loop:
    StrCmp $R2 "" done
    StrCmp $R2 "." more
    StrCmp $R2 ".." more
    StrCpy $R0 "occupied"
    Goto done
  more:
    FindNext $R1 $R2
    Goto loop
  done:
    FindClose $R1
  finish:
FunctionEnd

; Only suggest a numbered alternative on an interactive install. The user can
; still browse to any empty folder. Recheck before writing files.
!macro SuggestName result folder name extension
  StrCpy ${result} "${name}"
  StrCpy $0 1
  ${DoWhile} ${FileExists} "${folder}\${result}${extension}"
    !if "${extension}" == ""
      StrCpy $INSTDIR "${folder}\${result}"
      Call inspectFolder
      ${If} $R0 == "empty"
        ${ExitDo}
      ${EndIf}
    !endif
    ${If} $0 >= 99
      ${ExitDo}
    ${EndIf}
    IntOp $0 $0 + 1
    StrCpy ${result} "${name} ($0)"
  ${Loop}
!macroend

Function suggestFolder
  !insertmacro SuggestName $2 "${PROGRAM_HOME}" "${RELEASE_NAME}" ""
  StrCpy $INSTDIR "${PROGRAM_HOME}\$2"
  StrLen $0 "$INSTDIR"
  ${If} $0 > ${MAX_INSTALL_DIR}
    ; A redirected profile or a long username may consume the path budget.
    !insertmacro SuggestName $2 "${SHORT_HOME}" "${RELEASE_NAME}" ""
    StrCpy $INSTDIR "${SHORT_HOME}\$2"
  ${EndIf}
FunctionEnd

Function .onInit
  ; Match regional variants, including Chinese Windows with a non-mainland UI.
  System::Call 'kernel32::GetUserDefaultUILanguage() i.r0'
  IntOp $0 $0 & 0x3ff
  StrCpy $LANGUAGE ${LANG_ENGLISH}
  ${If} $0 == 4
    StrCpy $LANGUAGE ${LANG_SIMPCHINESE}
  ${ElseIf} $0 == 17
    StrCpy $LANGUAGE ${LANG_JAPANESE}
  ${ElseIf} $0 == 18
    StrCpy $LANGUAGE ${LANG_KOREAN}
  ${EndIf}
  ${Unless} ${Silent}
    !insertmacro MUI_LANGDLL_DISPLAY
  ${EndUnless}
  StrCpy $MicChoice ${BST_UNCHECKED}
  StrCpy $ShortcutChoice ${BST_CHECKED}
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "$(WrongPlatform)" /SD IDOK
    SetErrorLevel 10
    Abort
  ${EndIf}
  ; NSIS can silently fall back to InstallDir when /D= points at a file.
  ; A noninteractive install must honor the requested path or stop.
  SetShellVarContext current
  System::Call 'kernel32::GetCommandLineW() w.r0'
  ${StrStr} $1 "$0" " /D="
  ${If} ${Silent}
    ${If} $1 != ""
      StrCpy $1 $1 "" 4
      GetFullPathName $2 "$1"
      GetFullPathName $3 "$INSTDIR"
      ${If} $2 != $3
        SetErrorLevel 13
        Abort
      ${EndIf}
    ${Else}
      StrLen $0 "$INSTDIR"
      ${If} $0 > ${MAX_INSTALL_DIR}
        StrCpy $INSTDIR "${SHORT_HOME}\${RELEASE_NAME}"
      ${EndIf}
    ${EndIf}
  ${Else}
    ${If} $1 == ""
      Call suggestFolder
    ${EndIf}
    !insertmacro SuggestName $ShortcutName "$DESKTOP" "极其猫 ${RELEASE_NAME}" ".lnk"
  ${EndIf}
FunctionEnd

Function checkFolder
    StrLen $0 "$INSTDIR"
    IntCmp $0 ${MAX_INSTALL_DIR} pathOK pathOK
      MessageBox MB_ICONEXCLAMATION "$(PathTooLong)" /SD IDOK
      SetErrorLevel 11
      Abort
    pathOK:
    ClearErrors
    CreateDirectory "$INSTDIR"
    IfErrors notWritable
    Call inspectFolder
    StrCmp $R0 "unavailable" notWritable
    ${If} $R0 != "empty"
      MessageBox MB_ICONEXCLAMATION "$(FolderInUse)" /SD IDOK
      SetErrorLevel 12
      Abort
    ${EndIf}
    ClearErrors
    GetTempFileName $1 "$INSTDIR"
    IfErrors notWritable
    Delete "$1"
    IfErrors notWritable
    SetErrorLevel 0
    Return
    notWritable:
      MessageBox MB_ICONEXCLAMATION "$(NotWritable)" /SD IDOK
      SetErrorLevel 13
      Abort
FunctionEnd

Section "$(Product)" SEC_MAIN
    Call checkFolder
    SetOverwrite off
    SetOutPath "$INSTDIR"
    File /r "@PAYLOAD@\*.*"
    IfSilent done
    ; Keep silent extraction byte-for-byte identical to the build manifest.
    ClearErrors
    FileOpen $0 "$INSTDIR\tools\ui-language.txt" w
    IfErrors languageFailed
    FileWrite $0 "$(Locale)"
    FileClose $0
    IfErrors languageFailed languageReady
    languageFailed:
      MessageBox MB_ICONEXCLAMATION "$(LanguageNotSaved)" /SD IDOK
    languageReady:
    ${If} $MicChoice == ${BST_CHECKED}
      FileOpen $0 "$INSTDIR\tools\start-mic.flag" w
      FileWrite $0 "1"
      FileClose $0
    ${EndIf}
    ${If} $ShortcutChoice == ${BST_CHECKED}
      SetShellVarContext current
      SetOutPath "$INSTDIR"
      ; CopyFile with bFailIfExists preserves any existing shortcut, even on another drive.
      StrCpy $1 "$DESKTOP\$ShortcutName.lnk"
      IfFileExists "$1" shortcutFailed
      ClearErrors
      CreateShortCut "$INSTDIR\极其猫.lnk" "$INSTDIR\极其猫.exe"
      IfErrors shortcutFailed
      System::Call 'kernel32::CopyFileW(w "$INSTDIR\极其猫.lnk", w r1, i 1)i.r0'
      Delete "$INSTDIR\极其猫.lnk"
      StrCmp $0 0 shortcutFailed done
      shortcutFailed:
        MessageBox MB_ICONEXCLAMATION "$(NoShortcut)" /SD IDOK
    ${EndIf}
    done:
SectionEnd
