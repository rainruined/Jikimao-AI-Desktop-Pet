[简体中文](README.md) · English · [日本語](README.ja.md) · [한국어](README.ko.md)

# Gemini-chan · 极其猫

**AI Desktop Pet · AI Roleplay · Long-Term Memory · Voice Chat · Watch Along**

**[Download for Windows x64](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/download/v0.3.9/Gemini-Chan-0.3.9-Windows-x64.exe)** · [v0.3.9 release notes and checksums](https://github.com/rainruined/Jikimao-AI-Desktop-Pet/releases/tag/v0.3.9) · [Test results and known limitations](docs/verification-0.3.9.md)

**Gemini-chan is a Windows Live2D desktop pet for custom AI roleplay and voice chat.** Give each character a personality, a Live2D outfit, a voice and a shared backstory. Each has her own long-term memory, so she can remember which episode you watched together or pick up a conversation days later.

Use Gemini for character roleplay, or connect DeepSeek, an OpenAI-compatible API or local models like Ollama.

[What she can do](#what-she-can-do) · [Install on Windows](#install-on-windows) · [Voice or text](#voice-or-text) · [Choose a model](#choose-a-model) · [Create a character](#create-a-character) · [Try it out](#try-it-out) · [Watch & memory](#how-memory-works) · [Privacy](#privacy-and-backups)

![jikimao rests a finger on her cheek as she thinks](docs/media/companion.gif)

Turn on your mic and say **“I'm home. Today wiped me out.”**

<table>
  <tr>
    <td><img src="docs/media/friend.png" width="116" alt="Your childhood friend"></td>
    <td><strong>Your childhood friend who'd never admit she worries</strong><br>“Took you long enough. There's soup on the stove, and no, I wasn't waiting up for you.”</td>
  </tr>
  <tr>
    <td><img src="docs/media/host.png" width="116" alt="The late-night radio host"></td>
    <td><strong>A soft-spoken late-night radio host</strong><br>“Welcome home. This next song's for you, and I'll be right here when it ends.”</td>
  </tr>
</table>

Replies appear as captions by default. To hear your companion speak, open **Voice** in the control panel. Pick a voice, click **Preview**, then **Apply voice**.

*The conversations and player window are demos. **The Windows installer bundles both default Live2D outfits of jikimao (regular and chibi)** ready to use out of the box, and you can also import your own Live2D models for any custom character.*

## What she can do

| Area | Highlights |
| --- | --- |
| **Characters & desktop presence** | Create multiple characters with separate memories and outfits; eyes and head follow your cursor as you move or drag; multi-part touch reactions (head pats, cheek pokes, waving hand, star dance, skirt); four click-through modes and quick appearance switching from the right-click menu. |
| **Multilingual UI & voices** | Pick your UI language (Simplified Chinese, English, Japanese, Korean) independently from reply language (default bilingual JA+ZH or single-language); optional local voiceprint recognition with fast barge-in; VOICEVOX (with DirectML GPU fallback), context-aware AivisSpeech, local GPT-SoVITS, Edge, JA+ZH hybrid, Windows voices and custom local speech endpoints. |
| **Anime watch-alongs & recall** | Share your screen to watch shows together with live reactions; automatic character lookup via Bangumi (including newly introduced characters in original anime), spoiler-aware single-episode Bangumi reviews & MAL ratings, character arc tracking, cross-show parallels and a viewing diary calendar. |
| **Everyday desktop & media help** | Opt-in tools to launch apps and files, list/switch/close background browser windows and tabs, type single- or multi-line text and hotkeys across regular Windows apps, control PotPlayer and browser media seek/playback, read clipboard text or visually click on-screen elements. |
| **Drawing, timers & web lookup** | Ask her to draw pictures saved to **Chat & art**, set countdown reminders that pop up on time, dance when supported desktop players play music, enable occasional idle screen peeks, or look up memes, news and web pages. |
| **Long-term memory & time sense** | Remembers topics you save for next time, learns shared routines, recalls chats and shows by natural date (“two nights ago”, “last week”), and lets you explicitly ask her to remember or forget topics anytime. |

## Install on Windows

You'll need **64-bit Windows**. The installer, setup wizard, control panel and tray menu are available in **Simplified Chinese, English, Japanese and Korean**. This guide uses the English labels.

1. On this repository's GitHub page, open **Releases → v0.3.9 → Assets**. Download `Gemini-Chan-0.3.9-Windows-x64.exe` and `SHA256SUMS.txt`. The installer is unsigned. Check the source and verify the download using the steps below.
2. Double-click the EXE. Pick a language for installation and first launch, then choose an empty folder where you can save files. The installer includes Python and local speech recognition. By default, it creates a desktop shortcut and leaves the microphone off.
3. Leave **Launch Gemini-chan and open setup** checked and click **Finish**. Next time, use the shortcut or double-click `极其猫.exe` in the installation folder.

<details>
<summary>How do I check the download?</summary>

Open your download folder in File Explorer. Type `powershell` in the address bar, press Enter and run this command.

```powershell
Get-FileHash -LiteralPath '.\Gemini-Chan-0.3.9-Windows-x64.exe' -Algorithm SHA256
```

Open `SHA256SUMS.txt` and find the line for the EXE. Compare the full string of letters and numbers with the **Hash** value in PowerShell. If they differ, don't run the installer.

</details>

## Voice or text

**A voiceprint is optional.** On first launch, choose **Skip recording** to go straight to model selection. You can still type or turn on the mic for voice chat. Without a voiceprint, she may respond to other speakers too.

The mic is off by default. If you checked **Turn on the microphone at startup** during installation, it turns on automatically once you finish or dismiss the wizard, even if you skipped recording.

A voiceprint helps her tell your voice apart from bystanders or video dialogue—and lets you **naturally interrupt her mid-sentence** (verified locally in ~0.3s so playback stops immediately when you speak, without triggering on speaker output). To **record a voiceprint** in the wizard, mute your speakers first.

1. Click **Start recording** when you're ready. Allow microphone access if Windows asks.
2. Say **six sentences** in your usual speaking voice. You can use your own words. Speak for at least **1.5 seconds per sentence**, pause and wait for the next prompt.
3. The mic turns off after the sixth sentence. Click **Save voiceprint** within three minutes of starting, or **Cancel recording** to discard the samples.
4. Once saved, click **Choose a model**.

![Optional voiceprint setup with a sample sentence and buttons to start or skip recording](docs/media/voice.en.png)

The app processes enrollment audio on your PC and never uploads or keeps the recordings. When you confirm, it saves the features of your voice and related metadata in `记忆/声纹` inside the installation folder. **These files are unencrypted.** Regular voice chat may send audio to your chosen service.

To **record later**, go to **Settings & API → My voiceprint** in the control panel and click **Set up voiceprint**. The wizard skips enrollment if you already have a voiceprint. To change it, turn on the mic first and click **Record again**. Your original stays in place until you click **Replace voiceprint** and the save succeeds.

To **try it offline**, choose **Set up later** on the model selection screen. Right-click the Gemini-chan icon by the Windows clock and choose **Show or hide text box**. Type `What time is it?` and press Enter. She can tell you the time before you connect a model.

To **reopen setup**, hold **Ctrl + Alt** and right-click your companion, or choose **Open control panel** from the tray menu. Go to **Settings & API → Reopen setup** to return to model selection.

### Choose your languages and voices

- To change the **interface language**, use the selector in the setup wizard or control panel, or choose **Language** from the tray menu.
- In **Settings & API → Reply language**, keep **Japanese and Chinese (default)** or pick **English**, **简体中文**, **日本語** or **한국어**. Your choice applies from the next message and leaves the interface language unchanged.
- In **Voice**, each character can save her own TTS voice from **VOICEVOX** (tries DirectML GPU acceleration first, falls back to CPU), **AivisSpeech** (including context-aware tone switching based on expressions and dialogue), local **GPT-SoVITS** voicebanks, **Edge** multilingual voices, **JA+ZH hybrid**, **Windows offline voices**, or a **custom local OpenAI-compatible speech server**. If the chosen voice doesn't support your reply language, you'll see captions only.

## Choose a model

You can use Gemini, another model with an OpenAI-compatible API, or a model running on your PC. The installer includes neither a chat model nor an API key.

| If you have… | Choose | What to do |
| --- | --- | --- |
| An API key | **Cloud API** | Choose Google Gemini, xAI Grok or an OpenAI-compatible service. Check the address, paste your key and enter the name of a model your account can use. Custom cloud addresses must use HTTPS. Your provider may charge for usage. |
| A model running on your PC | **Local model** | Load your model in Ollama, LM Studio or llama.cpp. Choose the matching preset, check the port and click **List models** or type the model name. Leave the key blank if your server doesn't require one. |
| A third-party proxy you're authorized to run | **CLIProxy** (High risk) | Read the warning below. If you're unsure about permissions, choose the provider's API or a local model. |

Click **Apply and continue**, set up your character and send a message to test the connection. **Quitting clears the connection settings and key.** Reconnect in **Settings & API** next time. Your character and memories stay on your PC.

[![First-run wizard showing the connection options and character settings](docs/media/setup.en.gif)](docs/media/setup.en.png)

### Using DeepSeek

Choose **Cloud API → Other OpenAI-compatible cloud service**. Enter `https://api.deepseek.com` as the base URL, then your own API key and a model such as `deepseek-flash`. Leave off `/chat/completions`. Check [DeepSeek’s API guide](https://api-docs.deepseek.com/) for current model names.

When you speak, your PC transcribes your words and sends the text to the official DeepSeek chat API. You can still pick a voice to read replies aloud. Screen sharing requires an image-capable model.

### CLIProxy risk notice and disclaimer

> [!WARNING]
> Even a proxy running on your PC can log or forward conversations, memory excerpts, voice recordings and screen images. Using a proxy may violate your provider's terms and lead to account restrictions, suspension or unexpected charges.
>
> Gemini-chan supplies no proxy, account or authorization and cannot guarantee a third party's security or availability. Check where the proxy came from and what your provider allows. Proceed only if you have permission and accept these risks.

Start your own proxy at `http://127.0.0.1:8317/v1`. If it needs a key, enter only the proxy access key. Never paste an account password or session token. To continue, check **I’ve read the disclaimer, have permission and accept the risks.**

CLIProxy supports foreground chat only. Background model tasks stay off, including those needed to watch a show together.

## Create a character

**Both fields are optional.** Leave them blank on first launch to use the default personality. She'll call you **ご主人様**.

- **What to call you** can be your name or a nickname.
- **Character description** tells her who she is and how to respond. To try the radio host above, write “You host a late-night radio show. Speak softly. When I come home tired, give me a moment before asking about my day.”

Choose **Start chatting** or **Go to desktop**. If you'd like to create your character first, choose **Skip the connection and set up my character** when the wizard asks how you'd like to chat.

![Optional fields for your preferred form of address and the character's personality](docs/media/profile.en.png)

Change her personality later in **Studio → Character settings**. She keeps her memories when you change her outfit. Each new character has separate chats and viewing memories.

**Want to keep both characters?** Choose **New character** in **Studio**, give the new character a name and a personality, then open **Wardrobe**. Pick an outfit, click **Link and wear**, then **Save and switch**. Use the selector at the top of the studio to switch back.

**Both default Live2D outfits (regular and chibi)** are bundled directly in the Windows installer—complete with cursor eye-tracking, multi-part touch reactions, rich expressions and lip-sync out of the box.

On your desktop, she reacts smoothly without getting in your way:

- **Cursor gaze & multi-part touch**: Her eyes and head track your cursor as you move, click or drag across the desktop. Tap her hand for a wave, the star for a dance, her skirt to straighten it, or pat her head and poke her cheek repeatedly for layered reactions.
- **Per-outfit layout & quick switching**: Save a custom size and position for each outfit in **Appearance**, and switch between her regular form, chibi form, or your imported models anytime from the right-click **Switch appearance** submenu without losing memories.
- **Flexible click-through & clean HUD**: Switch between **Click through unless Ctrl + Alt is held**, **Click through in full screen only**, **Always click through**, and **Click the character to interact**, toggle **Reduce flicker** if needed, and hide the floating toolbar whenever you prefer operating from the right-click or tray menu.

You can also import your own Live2D (`.model3.json`) models in **Studio → Wardrobe** to build any character you like.

## Try it out

Click **Type** on the floating toolbar to open the text box. For voice chat, click **Mic off**. When it reads **Mic on**, start talking. If the toolbar is hidden, hold **Ctrl + Alt**, right-click your companion and select **Turn on microphone**. You can [record a voiceprint](#voice-or-text) later if you like.

### Open apps, files and websites

Try “Open ChatGPT”, “Could you launch Steam for me?”, or “Open my travel notes in Downloads”. If two apps or folders sound alike, just say “the second one” or mention what you use it for. Unfamiliar websites require your confirmation the first time.

![Gemini-chan responds to requests to open a website and launch an app](docs/media/desktop.gif)

### Get a hand with everyday tasks

In **Settings & API → Web and desktop tools**, enable the permission groups you want and click **Save tool permissions**. Enabled tools are invoked directly by the chat model in plain language—no rigid syntax required:

- **Windows & browser tabs**: With **Manage windows, browser tabs and apps** enabled, ask her to list open tabs, switch to or close tabs and windows by title or number even in the background (closing the last tab cleanly closes that window), close a page she just opened (“close that page”), or cleanly close **all browsers** / **all Edge windows** one by one (pausing on any save prompt, never force-killing). On Bilibili, YouTube and niconico, say **“Open the third video on YouTube”**.
- **Universal typing, hotkeys & screen control**: With **Typing and keyboard shortcuts** enabled, she can type single- or multi-line text and press common hotkeys across regular Windows apps (QQ, WeChat, browsers, VS Code, Terminal, Notepad, etc.), and press Send when you explicitly ask to send a message. Check the recipient first. Some browsers and custom controls can hide the focused field, so never dictate passwords, verification codes or API keys. With clipboard or mouse/vision tools enabled, she can also read plain clipboard text or click a named on-screen element (`click_on_screen`).
- **Media playback & seeking**: Control **PotPlayer** and **browser media sessions**—pause, resume, next/previous track or episode, mute/volume, plus exact jumps like “skip forward 1 minute 30 seconds”, “go back 10 seconds”, or “jump to 2:03”.
- **AI drawing & gallery**: Ask “Draw an orange cat waiting at a rainy train station.” Finished art pops up in the comic bubble (click to zoom) and is saved to **Chat & art** so you can revisit it anytime (“Show me the last drawing”).
- **Countdown timers**: Say “Remind me in 10 minutes to turn off the stove” or check/cancel active reminders anytime.
- **Web lookup & reading pages**: With **Search and read web pages** enabled, ask about memes (“What does ‘touch grass’ mean?”), live info, or paste a public URL for a summary. After reading external web pages or clipboard text, desktop write tools are automatically stripped for the rest of that turn to guard against prompt injection.

### Put on a song—or let her peek occasionally

- **Dance to your music**: Play music in Spotify, Apple Music, NetEase Cloud Music or QQ Music on desktop. When Windows confirms active **Music** playback with continuous audio output, she dances (supported Live2D outfits, including the bundled regular form) every 9–14 seconds while idle—checked purely locally with zero mic, screen capture or model calls. Toggle it anytime under **Appearance → Dance when music plays**. When your mic is on during music playback, local voiceprint verification protects against lyrics triggering replies (without a voiceprint, say “Gemini-chan” first; pause/skip commands still work directly).
- **Occasional idle peeks**: Outside watch-alongs, you can toggle **Allow occasional screen checks** from the right-click menu so she occasionally glances at your active window and chimes in naturally.

### Watch an episode together

1. Choose a model that accepts images. Under **Settings & API → More options**, allow background tasks for this connection and apply the settings.
2. Hide any private windows before sharing your screen. Play an episode in a player such as PotPlayer and say `一起来看视频吧` (or “Let's watch together”).
3. When you're done, say “Stop watching” or choose **Stop screen sharing** from the tray menu.

[![Watching along in PotPlayer, Gemini-chan teases Chitose for showing off. “Is he playing baseball or shooting a music video?”](docs/media/watch.gif)](docs/media/watch.png)

Watch-alongs also come with anime-specific tools:

- **Cast lookup & new characters**: Uses Bangumi cast cards (plus search clues when you ask “Who is that blue-haired character?”) to keep characters straight, including newly introduced characters in original anime.
- **Spoiler-aware episode reviews**: After finishing an episode, ask what viewers thought—she reads **Bangumi single-episode comments** and **MyAnimeList ratings (via Jikan)** without clicking external links and filters out later-episode spoilers where possible.
- **Character arcs & cross-show parallels**: Ask how a character has changed across episodes or whether her opinion of them shifted; while watching a new show, she may even spot a familiar trope and compare it to a character you watched before (configurable in **Settings & API**).

## How memory works

### Topics for next time & everyday habits

Tell her before signing off what you'd like to talk about next time (e.g., “Let's talk about seaside photography next time”). Days later in a new chat, ask “What did we say we'd talk about next time?”—she'll remember up to three pending topics until you tell her you're done. Unlike countdown timers, saved topics wait until you ask.

Shared greetings (“I'm home” / “Good night”) or preferred answer length repeated across different days gradually turn into familiar routines. Ask her what habits the two of you have picked up!

### Date-aware recall & forgetting on demand

- Ask by natural date: “How long since we last talked?”, “What did we watch last week?”, or “What did I mention two nights ago?”.
- Ask explicitly to **remember** a preference (“Remember I don't eat cilantro”), or **forget** a topic by keyword so it is archived out of future chats and diary recall.

### Shows you watched together

Ask “What anime did we watch yesterday?” and follow up with “What did I say about it that day?” or what **she** thought—the diary keeps her comments separate from yours.

Open **Diary** and pick a date to revisit a scene. Dots mark days you watched together; diamonds mark your own notes. Anything you write in **My notes** stays on your PC and isn't sent to the chat model.

![Choosing two dates in the diary to revisit a scene and what each person said](docs/media/calendar.gif)

## Troubleshooting

| Problem | What to try |
| --- | --- |
| Clicks go straight through the character | Hold **Ctrl + Alt** while you click or drag, or change the click-through mode from the tray menu. |
| I see captions but hear no voice | The app starts with captions only. Open **Voice**, preview a voice and click **Apply voice**. Check that your engine and voice support your reply language. |
| The local model list is empty | Check that your local server is running, a model is loaded and the port matches the preset, or type the model name manually. |
| Chat stopped working after I quit | Open **Settings & API** and reconnect. Quitting clears the connection and key. Your character and history stay in the installation folder. |

## Privacy and backups

- **What leaves your PC** depends on the services you choose. Your chat provider may receive messages and relevant memories; voice and screen features may send audio or images; online voices receive the text they read. Voice services and web tools have their own network settings even when your chat model runs locally.
- **Built-in guardrails**: Unfamiliar URLs ask for confirmation first; reading external web pages or clipboard text disables desktop write tools for the rest of that turn. The app checks window identity and blocks recognized password fields.
- **The installation folder** can contain chat history, character settings, gallery art, diary entries and any voiceprints you've enrolled. The app doesn't separately encrypt these files. Share only the original installer.
- **Before you update**, choose **Quit Gemini-chan** from the tray and copy the entire folder as a backup. Install the new version in a separate empty folder.

## What about mobile—and source extras?

- **Mobile companion idea**: Would you pick up a conversation on your phone on the way home, or flip through your viewing diary on the train? There's no release schedule yet—tell us in **Issues** what you'd want most.
- **Standalone QQ bot (source / dev)**: Running from source also includes an independent OneBot WebSocket QQ companion sharing character memories for private owner chats, allowlisted group chats, VOICEVOX voice notes, search and image generation, with desktop control tools strictly disabled ([docs/qq.md](docs/qq.md)).

## Artwork

Both outfits are based on [ZipZipPipe’s](https://space.bilibili.com/4168597) original Gemini catgirl artwork. Thanks for sharing her! See the [original illustration on Pixiv](https://www.pixiv.net/artworks/148186519) and [both designs on Bilibili](https://www.bilibili.com/video/BV1tE9XBbErS/).

ZipZipPipe asks that you **credit the artist and use the artwork only for non-commercial purposes**. The models and icons have separate terms.

## Further reading

Detailed guides (in Chinese): [Windows guide](docs/windows.md) · [Desktop controls](docs/desktop-controls.md) · [Voices & voiceprints](docs/voices.md) · [Web lookup & anime reviews](docs/research.md) · [Watch recall & parallels](docs/watch-recall.md) · [Memory & routines](docs/companion-growth.md) · [Time awareness](docs/time-awareness.md) · [QQ companion](docs/qq.md) · [Architecture](docs/architecture.md) · [Development](docs/development.md) · [0.3.9 verification](docs/verification-0.3.9.md)

The [server license](body/jikimao-server/LICENSE) and [component notices](tools/windows/Attributions.txt) cover their respective components.
