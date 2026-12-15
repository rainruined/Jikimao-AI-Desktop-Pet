# Jikimao Desktop Pet Frontend

A clean, open-source **React + TypeScript + Vite + Electron** desktop pet frontend built for jikimao-server compatible WebSocket backends.

## Features
- **Pure Desktop Pet Mode**: Frameless, transparent, always-on-top Live2D companion with smart focus & click-through handling (clicking/hovering the pet never steals keyboard focus from fullscreen players like PotPlayer).
- **Live2D Skin & Character Hot-Swap**: Built-in glassmorphism console (`Skins & Characters` tab) to switch character configs, hot-swap Live2D `.model3.json` models, tune scale/position sliders live, and preview expressions/motions.
- **Comic Speech Bubble & Thinking Indicator**: Head-anchored bilingual comic bubble (translation top / spoken line bottom), animated `• • •` thinking indicator, and generated image lightbox preview.
- **Watch-Together & Zero-Disk Idle Peek**:
  - Low-res background frame streaming + 16×9 luma pause detection for continuous anime watching memory.
  - Watch-mode Silero VAD v5 defers interruption to backend voiceprint verification so anime dialogue never cuts off the pet.
  - Pure in-memory `desktopCapturer` peek (zero temporary files written to disk).
- **Bring Your Own API**: Configure any OpenAI-compatible LLM endpoint (`base_url`, `api_key`, `model`, `temperature`) directly in the Settings tab with zero hardcoded credentials in source code.

## Quick Start
```bash
npm install
npm run typecheck
npm run build
npm run build:deploy
```

## Optional Electron Environment Variables
- `PET_TOP_GUARD_SCRIPT`: Optional path to a Win32 Z-order guard script (`keep_on_top.py`).
- `PET_TOP_GUARD_PYTHON`: Optional path to `pythonw.exe`.
- `PET_STOP_HOOK`: Optional cleanup batch script run on app exit.
