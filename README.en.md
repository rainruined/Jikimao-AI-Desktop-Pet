[简体中文](README.md) · English · [日本語](README.ja.md) · [한국어](README.ko.md)

# Gemini-chan · 极其猫

**Live2D desktop pet for Windows · AI roleplay · Long-term memory · Voice chat**

**[Download v0.4.0 for Windows x64](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/download/v0.4.0/Gemini-Chan-0.4.0-Windows-x64.exe)** · **[Website](https://rainruined.github.io/Jikimao-AI-Desktop-Pet/en/)** · [Release notes and checksums](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/tag/v0.4.0) · [Test results and known limitations (Chinese)](docs/verification-0.4.0.md)

Tell jikimao you’re taking your camera to the coast. A few days later, pick up where you left off. She might remember the lighthouse you wanted to shoot and tease you about the memory card you forgot last time.

Describe the character you want, choose a voice and talk to her while you work or play. Try Gemini for roleplay, connect xAI Grok or DeepSeek, or run a model on your PC.

**New in v0.4.0 · [12 offline voices](#voice-or-text)** — 4 Japanese, 5 American English and 3 Mandarin. Open **Voice → Built-in voices** to listen and pick a voice for each character. For a first listen, choose **Try the desktop pet → Say hi** and press Enter. No API key or microphone needed.

![jikimao remembers a trip to the lighthouse. Switching to Grok-chan brings back an argument over a rematch.](docs/media/companion.en.gif)

[Install on Windows](#install-on-windows) · [First launch](#first-launch) · [Connect a model](#choose-a-model) · [Create a character](#create-a-character) · [Voice chat](#voice-or-text) · [Memory](#how-memory-works) · [Desktop controls](#try-it-out) · [Privacy](#privacy-and-backups)

## Meet Grok-chan

Beat Grok-chan at a game and she’ll tell you it was a warm-up. Ask why she’s already got her phone out.

> “I’m sending Dad the replay. He’ll know how you cheated.”

This vampire heiress is a new character with her own [English profile](docs/characters/grok-chan.en.txt), Live2D model, chat history, long-term memory and model connection. The phone is one of her animations. Try it in **Studio → Reactions → Check phone**.

Click the name at the top left of the control panel to switch characters. You can keep jikimao on Gemini while Grok-chan uses xAI or a local model. Switching between jikimao’s regular and chibi outfits keeps the same conversation.

[![Studio switches between Grok-chan’s full and upper body views, then plays her Check phone animation.](docs/media/grok.en.gif)](docs/media/grok.en.png)

Grok-chan speaks American English by default. Her preset uses xAI’s `grok-4.7`. With **Use two Grok models** on, 4.3 handles casual chat and 4.7 handles images, web searches and desktop actions. You’ll need your own connection.

## One line, two roles

You get home, drop your bag and say **“I’m home. Today wiped me out.”** How she answers depends on the role you wrote for her.

<table>
  <tr>
    <td><img src="docs/media/friend.png" width="116" alt="jikimao as a childhood friend"></td>
    <td><strong>The childhood friend who’d never admit she was worried</strong><br>“Took you long enough. There’s soup on the stove. And no, I wasn’t waiting up for you.”</td>
  </tr>
  <tr>
    <td><img src="docs/media/host.png" width="116" alt="jikimao as a late-night radio host"></td>
    <td><strong>The late-night radio host</strong><br>“There’s my last caller. Welcome home. How about I put on a record while you catch your breath?”</td>
  </tr>
</table>

## Install on Windows

You’ll need 64-bit Windows. The installer includes Python, local speech recognition, offline voices, both of jikimao’s Live2D outfits and Grok-chan. You can choose English, Simplified Chinese, Japanese or Korean during installation.

Each character keeps her original voice and language. Subtitles default to the language you chose during installation. If the two languages match, you see just one line. For example, if you install in English, Gemini-chan speaks Japanese with English subtitles and Grok-chan replies in English on a single line.

1. Download `Gemini-Chan-0.4.0-Windows-x64.exe` and `SHA256SUMS.txt` from the [release page](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/tag/v0.4.0). The installer is unsigned. Check the file before running it.
2. Double-click the EXE. Keep the suggested folder under `%LOCALAPPDATA%\Programs\Jikimao` or click **Browse** to pick another empty folder you can write to.
3. Leave **Launch Gemini-chan and open setup** checked, then click **Finish**. Next time, use the desktop shortcut or double-click `极其猫.exe` in the installation folder.

<details>
<summary>How to check the installer with PowerShell</summary>

Open your download folder in File Explorer. Type `powershell` in the address bar and press Enter. Run the following command.

```powershell
Get-FileHash -LiteralPath '.\Gemini-Chan-0.4.0-Windows-x64.exe' -Algorithm SHA256 | Select-Object -ExpandProperty Hash
```

Compare the full result with the line for the EXE in `SHA256SUMS.txt`. If the values differ, don’t run the installer.

</details>

## First launch

1. The first option shows **Gemini-chan** in her regular outfit. You can also pick **Grok-chan** or choose **New character** to [import your own Live2D model](#create-a-character).
2. Choose **Try the desktop pet**. Click **Say hi** and press Enter to hear a preset greeting offline. You don’t need an API key or a mic. The exchange stays out of chat history and memory. **Ask the time** and the diary work offline too.
3. For a conversation, choose **Connect a chat model** on the welcome screen or in the desktop text box. The connection belongs to the character you picked. You can [set up a voiceprint](#optional-voiceprint) now or later.

[![Choose a character, explore connection options and select a local model in the setup wizard.](docs/media/setup.en.gif)](docs/media/setup.en.png)

Press Esc to close the desktop text box, then click the app icon by the Windows clock to open the control panel. You can resize or minimize it like any Windows app. Open **Chat** to pick up a conversation. Choose **On desktop** to keep typing beside your companion. Both windows share the same draft. Press **Ctrl + K** in the panel to find a feature.

In **Settings & API**, each character has her own **Chat model**, **Reply language**, **Co-watching & usage** and **Permissions**. All characters share **About me** and **Mic & interface**. You can override your nickname for one character in **Studio**.

## Choose a model

You’ll need your own API key or a model running on your PC for open-ended conversation. Cloud providers may charge for usage.

| You have | Choose | What to do |
| --- | --- | --- |
| A provider’s API key | **Cloud API** | Stop screen sharing. Select Google Gemini, xAI Grok, DeepSeek or another OpenAI-compatible service. Check the address and model name, then paste your key into **API key**. Custom cloud addresses must use HTTPS. |
| A model on this PC | **Local model** | Start Ollama, LM Studio or llama.cpp and load a model. Pick the matching preset, check the port, then click **List models** or type the model name. Leave the key blank unless the server requires one. |
| A proxy you run and have permission to use | **CLIProxy (high risk)** | Read the [risk notice](#cliproxy-risk-notice-and-disclaimer) before connecting. |

**Using DeepSeek?** Choose **Cloud API → DeepSeek**. The app fills in `https://api.deepseek.com`. Leave off `/chat/completions` and choose a [model available to your account](https://api-docs.deepseek.com/). With the official DeepSeek chat API, the app transcribes speech on your PC and sends the text.

Click **Apply and continue** and finish setup. To test the model, ask “What should we call our late-night radio show?” Asking for the time only tests the local clock.

Each character remembers her own model and service address. To change either, switch to that character and open **Settings & API → Chat model**. The app clears keys when you quit unless you opt to remember a key for that character. Saved keys are encrypted under your Windows account.

### CLIProxy risk notice and disclaimer

> [!WARNING]
> A proxy can log or forward chats, memory excerpts, audio and screen images, even when it runs on your PC. Using one may violate your provider’s terms and could lead to account restrictions, suspension or unexpected charges.
>
> Gemini-chan supplies no proxy, account or authorization and cannot guarantee a third party’s security or availability. Check the source and your provider’s terms. Proceed only if you have permission and accept the risks.

The preset uses `http://127.0.0.1:8317/v1`. Enter only the proxy access key if required. **Never enter an account password or session token.** Read and accept the disclaimer each time you start the app. CLIProxy supports foreground chat only. Background tasks, including watching a show together, stay off.

## Create a character

**Bring your own Live2D model.** On the welcome screen, choose **New character** with the Live2D label.

1. Click **Choose file** for a `.model3.json` file or a ZIP containing one model. Keep the model’s textures and other files together. You can also click **Folder** to select the whole model folder.
2. Check the preview. Keep the suggested name or edit it. Describe the character in your own words, or leave the description blank to use the example shown.
3. Click **Create and switch**. Choose **Try the desktop pet** or **Connect a chat model** for your new character.

If you go back before creating the character, your current companion stays selected. The imported outfit remains on this PC. You can find it in **Studio → Wardrobe → Choose an unassigned outfit**.

**Start with jikimao.** Leave **What to call you** and **Character description** blank and she’ll use her default personality and call you **ご主人様**. To try the radio host, paste this into **Character description**.

> You host a late-night radio show. I’m your last caller every night. Before you sign off, give today’s story a song title.

![The profile screen calls the user Alex and gives jikimao a late-night radio show.](docs/media/profile.en.png)

Choose **Start chatting** or **Go to desktop**. To write the profile before choosing a model, select **Skip the connection and set up my character**. Edit either character’s personality later in **Studio → Character settings**.

To keep both personalities, choose **Studio → New character**. Give the new character a name and personality, then select **Regular** or **Chibi** under **Start with a built-in outfit**. Choose **Save and switch** to set up her connection now, or **Save only** to come back later.

**Just changing outfits?** Open **Studio → Wardrobe**, click the **Regular** or **Chibi** card and choose **Save and apply**. You can also import an outfit here. In **Appearance**, choose **Full body** or **Upper body** for each regular outfit.

Characters can share an outfit and still have separate memories. If you remove a character, you have 30 days to restore her from **Recently deleted** unless you erase her permanently. The original Gemini-chan stays on the list.

## Voice or text

Click **Type** on the floating toolbar to write a message. For voice chat, click **Mic off** and wait for **Mic on**. If you’ve hidden the toolbar, right-click your companion and choose **Turn on microphone**.

**You can type and hear her reply with the mic off.** The Windows app includes offline voices in Japanese, American English and Mandarin. Grok-chan speaks American English by default.

Grok-chan uses Sassy, one of 12 built-in voices. It runs on your CPU, so new lines can take a few seconds. Try Bella for a quicker reply. Choose “Use automatic voice” to follow the reply language again.

Gemini-chan’s default Japanese voice is **VOICEVOX:猫使ビィ** (style 58, 1.05× speed). It works without installing or launching VOICEVOX separately.

In **Voice → Built-in voices**, click a name to hear a sample. The default voice follows the primary reply language. Click **Apply voice** to keep a particular voice for this character, or **Use subtitles only** for quiet replies. With bilingual replies, you can pick a voice for either line.

For Korean-only replies, choose an installed Korean Windows voice or a compatible online voice such as Edge. If no voice matches, you’ll still see subtitles. Other options include an external VOICEVOX engine, AivisSpeech, local GPT-SoVITS, a Japanese and Chinese hybrid, and a local OpenAI-compatible speech server.

The external VOICEVOX engine tries DirectML acceleration before falling back to the CPU. AivisSpeech can adjust its tone to the dialogue and expression.

Changing the interface language in the control panel or tray menu leaves each character’s replies and subtitles unchanged.

To adjust one character’s replies, select her and open **Settings & API → Reply language**. Pick one language or pair any two of English, Chinese, Japanese and Korean. You can swap the lines or turn off translation. Choose **Restore character defaults** to return to her original language and the subtitle language you chose during installation. Changes apply to the next reply.

### Optional voiceprint

You can use the mic without enrolling. A voiceprint helps her tell when it’s you speaking, even if you interrupt her or a video is playing nearby. The mic is off by default. If you chose **Turn on the microphone at startup** during installation, it turns on after setup even if you skipped recording.

![The optional voiceprint screen shows the first of six sentences and offers Start recording or Skip recording.](docs/media/voice.en.png)

<details>
<summary>How to record or replace a voiceprint</summary>

1. Mute your speakers. Select **Start recording** and allow microphone access if Windows asks.
2. Say six sentences in your normal voice, at least 1.5 seconds each. Pause for the next prompt after each one.
3. Click **Save voiceprint** within three minutes of starting or **Cancel recording** to discard the samples. The mic turns off when you finish or cancel. Choose **Back to welcome** or **Back to settings**.

To enroll later, open **Settings & API → Mic & interface → My voiceprint** and click **Set up voiceprint**. To replace an existing voiceprint, choose **Record again**, then **Start recording**. The original remains until **Replace voiceprint** succeeds.

</details>

Enrollment runs on your PC. The app discards the recordings and saves voice features and metadata only after confirmation, unencrypted, in `记忆/声纹` inside the installation folder. Regular voice chat may send audio to your provider.

With a direct xAI connection, **Use Grok Voice 3.0 for microphone input** is off by default. Turning it on sends clips to xAI for separately billed transcription. It leaves your chosen speaking voice unchanged.

## How memory works

Remember that trip to the coast? One of jikimao’s memory cards says, “We’re shooting the lighthouse on Saturday. Pack a memory card.”

Open **Memories** to review promises, preferences and recent events. Choose **Add a memory**, write “Oat lattes, easy on the ice” and click **Remember**. The app may include relevant cards in messages to your chat model. Archiving a card removes it from active memory and keeps the original text and chat history on your PC.

![Four memory cards cover a promise to avoid spoilers, the lighthouse trip, oat lattes and piano music on rainy days.](docs/media/memory.en.png)

- **Pick up a conversation.** Say “Let’s talk about seaside photography next time.” A few days later, ask “What were we going to talk about?” She can recall up to three open topics. Tell her when you’ve finished one. Use a timer if you want an alert.
- **Build a routine.** Say good night to each other on different days and she may pick up the habit. With chat memory enabled, topics and routines draw on up to 384 recent messages from the past 60 days for that character.
- **Ask about a specific day.** Try “What did we watch last week?” or “What did I say about it that night?” You can also ask her to remember a preference or forget a topic by keyword.

### Revisit a show in the diary

A blue scarf turns up again two episodes later. Open **Diary**, pick the two dates and compare what you each said about it. Dots mark days you watched together and diamonds mark your own notes. Deleting a chat leaves the viewing diary intact.

![Two episodes feature the same blue scarf. Selecting each date in the diary brings back the scene and the conversation.](docs/media/calendar.en.gif)

**For private notes, use Diary → My notes.** Those entries stay on your PC and aren’t sent to the chat model.

## Try it out

Ask “Open YouTube” or “Open Notepad.” You can also ask for a file by name, such as “Open my travel notes in Downloads.” If two results sound alike, try “the second one.” Unfamiliar websites ask for confirmation the first time.

![In her regular and chibi outfits, jikimao opens YouTube and Notepad while replying on the desktop.](docs/media/desktop.en.gif)

To enable more tools, open **Settings & API → Permissions**. Choose the tools you want and click **Save tool permissions**.

| Try saying | What to expect |
| --- | --- |
| “Switch to the second tab in Edge.” | In supported browsers, list, switch to or close tabs and windows by title or number, even in the background. Closing a window may bring up a save prompt. |
| “Open the third video on YouTube.” | On YouTube, Bilibili and niconico, she counts visible video links that Windows accessibility tools can identify. |
| “Type ‘I’m here.’” | Click an empty message box first. **Typing and keyboard shortcuts** can fill in a draft or enter multiline text. Ask explicitly to send a message. She checks the recipient and message before sending. Verify the result in the chat app. |
| “Go back ten seconds.” | Pause, resume, change the volume or jump to a time in PotPlayer and supported browser media sessions. |
| “Draw an orange cat waiting at a rainy train station.” | With image generation configured, click the drawing to enlarge it or reopen it in **Gallery**. |
| “Remind me in ten minutes to take a break.” | Set a countdown, ask how much time is left or cancel it. |
| “What does ‘touch grass’ mean?” | Enable **Search and read web pages** and use a connection that supports search. The provider receives the query and may charge extra. |

<details>
<summary>Desktop reactions, click-through settings and music</summary>

- Her eyes follow the cursor. Try a head pat, a poke on the cheek or a tap on the star. Reactions vary by outfit.
- Right-click and choose **Switch appearance** to change outfits. **Appearance** saves size and position by outfit. You can also hide the toolbar or reduce flicker.
- Click your companion to interact or drag her to move her. By default, clicks pass through her when the active app is in full screen on the same monitor. To change this, right-click the tray icon and choose **Mouse interaction**.
- Play a song in a supported desktop app such as Spotify or Apple Music. When Windows reports music playback and continuous sound from the same app, she can dance about every 9–14 seconds while idle. The check uses no microphone, screenshot or model call. Turn it off in **Appearance → Dance when music plays**.
- **Allow occasional screen checks** lets her comment on your active window outside a watch session. Close private windows before enabling it.

</details>

### Watch an episode together

1. Connect a model that can read images. Enable background tasks under **Settings & API → Chat model → More options** and apply the change.
2. Hide private windows and notifications. Play an episode in PotPlayer and click **Co-watch** or say “Let’s watch together.” The control panel itself may appear in the shared image.
3. When you’re done, choose **Stop screen sharing** from the tray menu.

[![In a simulated PotPlayer window, jikimao wonders whether Chitose is playing baseball or shooting a music video.](docs/media/watch.en.gif)](docs/media/watch.en.png)

Ask “Who’s that blue-haired character?” or “What did people think of this episode?” She can look up cast details and episode comments on Bangumi, check MyAnimeList ratings via Jikan and compare a character with someone from a show you watched earlier. Online lookups can reveal spoilers. Open **Settings & API → Co-watching & usage** to set daily limits and choose how often she comments.

## Troubleshooting

| Problem | What to try |
| --- | --- |
| I can’t find the control panel. | Press Esc to close the desktop text box, then click the tray icon by the Windows clock. You can also right-click your companion and choose **Open control panel**. |
| Clicks go through my companion. | Exit full screen or right-click the tray icon and choose **Mouse interaction → Click the character to interact**. |
| I see subtitles but hear no voice. | Open **Voice**, click a voice that matches a reply language to test it, then select **Apply voice**. You can leave the mic off. |
| The local model list is empty. | Check that the server is running, the model is loaded and the port matches the preset. You can also type the model name. |
| Chat stopped working after I quit. | Check the selected character in **Settings & API → Chat model**. Re-enter your key if you didn’t save it. If you use CLIProxy, review and accept the disclaimer again. |

## Privacy and backups

- **Cloud services** may receive messages, relevant memories, voice clips or screen images. Online voices receive the text they read. Voice services and web tools have separate network settings even if your chat model runs locally. Check your provider’s fees before enabling background tasks.
- **Desktop permissions** can let the app read clipboard text, type into another window or click an on-screen control. After reading a web page or clipboard text, the app disables desktop actions that can make changes for the rest of that turn. Never dictate passwords, verification codes or API keys.
- **Before updating**, choose **Quit Gemini-chan** from the tray and back up the entire installation folder. Install the update in a separate empty folder. Chats and settings stay in the old folder until you move them. Deleting that folder also deletes the memories inside it.
- **Share only the original installer.** Your installed copy can contain chats, diary entries, character profiles, artwork and voiceprints. The app doesn’t separately encrypt those files.

## Also in the project

- **QQ companion for developers.** The [standalone OneBot companion](docs/qq.md) can share a character’s memory in private chats and approved groups. It supports VOICEVOX voice notes, search and image generation. Desktop controls stay disabled.
- **Mobile companion.** Would you pick up a conversation on the train or revisit a scene from last night’s show? [Tell us what you’d use on your phone](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/issues). There’s no mobile release date yet.

## Artwork

Both of jikimao’s Live2D outfits are based on the original Gemini catgirl artwork by [ZipZipPipe](https://space.bilibili.com/4168597). See the [original illustration on Pixiv](https://www.pixiv.net/artworks/148186519) and [both designs on Bilibili](https://www.bilibili.com/video/BV1tE9XBbErS/). Please **credit the artist and use the artwork only for non-commercial purposes**.

rainruined supplied the Grok-chan V6 Live2D model. Models and icons have separate terms. Check the applicable permissions before reusing or redistributing any character assets. The project is independent of the model providers.

The [server license](body/jikimao-server/LICENSE) and [component notices](tools/windows/Attributions.txt) cover their respective components.

## Further reading

These detailed guides are in Chinese.

[Windows guide](docs/windows.md) · [Desktop controls](docs/desktop-controls.md) · [Voices and voiceprints](docs/voices.md) · [Web lookup and anime reviews](docs/research.md) · [Watch recall and parallels](docs/watch-recall.md) · [Memory and routines](docs/companion-growth.md) · [Time awareness](docs/time-awareness.md) · [QQ companion](docs/qq.md) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [Test results](docs/verification-0.4.0.md)
