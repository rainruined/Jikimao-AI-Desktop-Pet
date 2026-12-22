import asyncio
import re
import unicodedata
from typing import Optional, Union, Any, List, Dict
import numpy as np
import json
from loguru import logger

from ..message_handler import message_handler
from .types import WebSocketSend, BroadcastContext
from .tts_manager import TTSTaskManager
from ..agent.output_types import SentenceOutput, AudioOutput
from ..agent.input_types import BatchInput, TextData, ImageData, TextSource, ImageSource
from ..asr.asr_interface import ASRInterface
from ..live2d_model import Live2dModel
from ..tts.tts_interface import TTSInterface
from ..utils.stream_audio import prepare_audio_payload
from .. import jikimao_audio_input
from .. import jikimao_voiceprint, mic_filter, voice_cues


# Convert class methods to standalone functions
def create_batch_input(
    input_text: str,
    images: Optional[List[Dict[str, Any]]],
    from_name: str,
    metadata: Optional[Dict[str, Any]] = None,
) -> BatchInput:
    """Create batch input for agent processing"""
    return BatchInput(
        texts=[
            TextData(source=TextSource.INPUT, content=input_text, from_name=from_name)
        ],
        images=[
            ImageData(
                source=ImageSource(img["source"]),
                data=img["data"],
                mime_type=img["mime_type"],
            )
            for img in (images or [])
        ]
        if images
        else None,
        metadata=metadata,
    )


async def process_agent_output(
    output: Union[AudioOutput, SentenceOutput],
    character_config: Any,
    live2d_model: Live2dModel,
    tts_engine: TTSInterface,
    websocket_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    translate_engine: Optional[Any] = None,
) -> str:
    """Process agent output with character information and optional translation"""
    output.display_text.name = character_config.character_name
    output.display_text.avatar = character_config.avatar

    full_response = ""
    try:
        if isinstance(output, SentenceOutput):
            full_response = await handle_sentence_output(
                output,
                live2d_model,
                tts_engine,
                websocket_send,
                tts_manager,
                translate_engine,
            )
        elif isinstance(output, AudioOutput):
            full_response = await handle_audio_output(output, websocket_send)
        else:
            logger.warning(f"Unknown output type: {type(output)}")
    except Exception as e:
        logger.error(f"Error processing agent output: {e}")
        await websocket_send(
            json.dumps(
                {"type": "error", "message": f"Error processing response: {str(e)}"}
            )
        )

    return full_response


async def handle_sentence_output(
    output: SentenceOutput,
    live2d_model: Live2dModel,
    tts_engine: TTSInterface,
    websocket_send: WebSocketSend,
    tts_manager: TTSTaskManager,
    translate_engine: Optional[Any] = None,
) -> str:
    """Handle sentence output type with optional translation support"""
    full_response = ""
    async for display_text, tts_text, actions in output:
        logger.debug(f"🏃 Processing output: '''{tts_text}'''...")

        if translate_engine:
            if len(re.sub(r'[\s.,!?，。！？\'"』」）】\s]+', "", tts_text)):
                tts_text = translate_engine.translate(tts_text)
            logger.info(f"🏃 Text after translation: '''{tts_text}'''...")
        else:
            logger.debug("🚫 No translation engine available. Skipping translation.")

        full_response += display_text.text
        await tts_manager.speak(
            tts_text=tts_text,
            display_text=display_text,
            actions=actions,
            live2d_model=live2d_model,
            tts_engine=tts_engine,
            websocket_send=websocket_send,
        )
    return full_response


async def handle_audio_output(
    output: AudioOutput,
    websocket_send: WebSocketSend,
) -> str:
    """Process and send AudioOutput directly to the client"""
    full_response = ""
    async for audio_path, display_text, transcript, actions in output:
        full_response += transcript
        audio_payload = prepare_audio_payload(
            audio_path=audio_path,
            display_text=display_text,
            actions=actions.to_dict() if actions else None,
        )
        await websocket_send(json.dumps(audio_payload))
    return full_response


async def send_conversation_start_signals(websocket_send: WebSocketSend) -> None:
    """Send initial conversation signals"""
    await websocket_send(
        json.dumps(
            {
                "type": "control",
                "text": "conversation-chain-start",
            }
        )
    )
    await websocket_send(json.dumps({"type": "full-text", "text": "Thinking..."}))


async def _voice_off():
    return jikimao_voiceprint.VoiceCheck("off")


_ASR_MARKER = re.compile(
    r"<\s*\|[^<>]{0,64}\|\s*>|"
    r"[\[<(【]\s*(?:blank[ _-]*audio|no[ _-]*(?:speech|audio|sound)(?: detected)?|"
    r"sil(?:ence)?|unk(?:nown)?|inaudible|empty|noise|background noise|music|"
    r"laughter|laughing|applause|singing|cough(?:ing)?|breathing|"
    r"静音|无声|无语音|噪音|噪声|杂音|音乐|笑声|掌声|無音|音楽|雑音|笑い声|음악|무음|잡음)\s*[\])>】]",
    re.I,
)


def _has_meaningful_speech(text: Optional[str]) -> bool:
    """Filter marker-only ASR output without dropping short replies or spoken words like 'music'."""
    if not isinstance(text, str):
        return False
    words = _ASR_MARKER.sub("", unicodedata.normalize("NFKC", text))
    return any(ch.isalnum() for ch in words)


async def verified_transcript(route, audio, local, voice, send, metadata, *, connected=lambda: True):
    """Refine only actual speech, after the local speaker and playback gates."""
    if route is None or voice.decision not in ("owner", "off"):
        return local
    if not _has_meaningful_speech(local):
        return None
    if voice.decision == "off" and jikimao_voiceprint.is_text_echo(local):
        return None
    result = await route.recognize(audio, local, send, connected=connected)
    if not result or (voice.decision == "off" and jikimao_voiceprint.is_text_echo(result)):
        return None
    if metadata is not None:
        cue = await asyncio.to_thread(voice_cues.describe, audio)
        if cue:
            metadata["_voice_cue"] = cue
    return result if connected() and route.valid() else None


async def process_user_input(
    user_input: Union[str, np.ndarray],
    asr_engine: ASRInterface,
    websocket_send: WebSocketSend,
    check_voice: bool = True,
    watching_screen: bool = False,
    metadata: Optional[Dict[str, Any]] = None,
    voice_route=None,
) -> Optional[str]:
    """Process user input, converting audio to text if needed.

    极其猫补丁：
      - 极其猫自己的回声（self）、或正在一起看屏幕时的非主人声音、或非主人的无文字杂音 → 返回 None（安静结束）
      - 平时非主人的有效说话（stranger）→ 保留文字并在 metadata["speaker"] 标记为 "stranger"，让大脑意识到不是主人
    """
    if isinstance(user_input, np.ndarray):
        if voice_route is not None and not mic_filter.local_recognizer(asr_engine):
            # This option never delegates the local fallback to a second cloud.
            return None
        logger.info("Transcribing audio input...")
        # 声纹判断和语音识别同时跑，不多等
        voice_task = asyncio.create_task(
            mic_filter.classify(user_input, watching=watching_screen) if check_voice else _voice_off()
        )
        input_text = metadata.pop("_local_watch_transcript", None) if metadata is not None else None
        if input_text is None:
            input_text = await asr_engine.async_transcribe_np(user_input)
        voice = await voice_task
        # Group chat opts out of speaker filtering and still expects a string.
        meaningful = not check_voice or _has_meaningful_speech(input_text)
        if meaningful and voice.decision == "stranger" and jikimao_voiceprint.is_text_echo(
            input_text, voice.pet_score
        ):
            voice = jikimao_voiceprint.VoiceCheck(
                "self", voice.score, voice.threshold, voice.pet_score
            )

        if check_voice:
            await mic_filter.report(websocket_send, voice)
        if not meaningful or voice.decision in ("unverified", "playback", "enrolling", "stop_only"):
            return None
        if voice.decision == "self":
            logger.info(
                f"🔇 声纹判定是极其猫自己的回声（主人 {voice.score:.2f}，自身 {voice.pet_score or 0:.2f}），不理：{input_text}"
            )
            return None

        if voice.decision == "stranger":
            if watching_screen:
                logger.info(
                    f"🔇 正在一起看屏幕，声纹 {voice.score:.2f} < {voice.threshold:.2f}（视频/旁人声音），不理：{input_text}"
                )
                return None
            logger.info(
                f"👤 声纹 {voice.score:.2f} < {voice.threshold:.2f}，不是主人（别人的声音）：{input_text}"
            )
            if metadata is not None:
                metadata["speaker"] = "stranger"
                metadata["voice_score"] = voice.score
                if not metadata.get("user_audio_b64"):
                    encoded = jikimao_audio_input.audio_np_to_wav_b64(user_input)
                    if encoded:
                        metadata["user_audio_b64"], metadata["user_audio_secs"] = encoded
            await websocket_send(
                json.dumps(
                    {
                        "type": "user-input-transcription",
                        "text": f"（别人的声音）{input_text}",
                    }
                )
            )
            return input_text

        if voice.decision == "owner":
            logger.debug(f"声纹 {voice.score:.2f} ≥ {voice.threshold:.2f}，是主人")
            if metadata is not None:
                metadata["speaker"] = "owner"
                metadata["voice_score"] = voice.score
        # 极其猫补丁：把原声压成内存 wav base64 给 Gemini 原生听（0 显存、准度拉满）
        if voice_route is not None and check_voice:
            input_text = await verified_transcript(voice_route, user_input, input_text, voice, websocket_send, metadata)
            if not input_text:
                return None
            if metadata is not None:
                prefix = metadata.pop("_voice_prefix", "")
                if prefix:
                    from ..desktop_controls.commands import independent_voice_command
                    from ..watch_intent import watch_request
                    if not (watch_request(input_text) or independent_voice_command(input_text, watching=watching_screen)):
                        input_text = f"{prefix} {input_text}"
                if isinstance(metadata.get("_turn_state"), dict):
                    metadata["_turn_state"]["input_text"] = input_text
        elif metadata is not None and not metadata.get("user_audio_b64"):
            encoded = jikimao_audio_input.audio_np_to_wav_b64(user_input)
            if encoded:
                metadata["user_audio_b64"], metadata["user_audio_secs"] = encoded
        await websocket_send(
            json.dumps({"type": "user-input-transcription", "text": input_text})
        )
        return input_text
    return user_input


async def finalize_conversation_turn(
    tts_manager: TTSTaskManager,
    websocket_send: WebSocketSend,
    client_uid: str,
    broadcast_ctx: Optional[BroadcastContext] = None,
) -> None:
    """Finalize a conversation turn"""
    if tts_manager.task_list:
        await tts_manager.drain()
        response = await message_handler.wait_for_response(
            client_uid, "frontend-playback-complete", timeout=180,
            on_registered=lambda: websocket_send(json.dumps({"type": "backend-synth-complete"})),
        )
        jikimao_voiceprint.note_pet_playback_done()

        if not response:
            logger.warning("No playback completion response")

    await websocket_send(json.dumps({"type": "force-new-message"}))

    if broadcast_ctx and broadcast_ctx.broadcast_func:
        await broadcast_ctx.broadcast_func(
            broadcast_ctx.group_members,
            {"type": "force-new-message"},
            broadcast_ctx.current_client_uid,
        )

    await send_conversation_end_signal(websocket_send, broadcast_ctx)


async def send_conversation_end_signal(
    websocket_send: WebSocketSend,
    broadcast_ctx: Optional[BroadcastContext],
    session_emoji: str = "😊",
) -> None:
    """Send conversation chain end signal"""
    chain_end_msg = {
        "type": "control",
        "text": "conversation-chain-end",
    }

    await websocket_send(json.dumps(chain_end_msg))

    if broadcast_ctx and broadcast_ctx.broadcast_func and broadcast_ctx.group_members:
        await broadcast_ctx.broadcast_func(
            broadcast_ctx.group_members,
            chain_end_msg,
        )

    logger.info(f"😎👍✅ Conversation Chain {session_emoji} completed!")


def cleanup_conversation(tts_manager: TTSTaskManager, session_emoji: str) -> None:
    """Clean up conversation resources"""
    tts_manager.clear()
    logger.debug(f"🧹 Clearing up conversation {session_emoji}.")


EMOJI_LIST = [
    "🐶",
    "🐱",
    "🐭",
    "🐹",
    "🐰",
    "🦊",
    "🐻",
    "🐼",
    "🐨",
    "🐯",
    "🦁",
    "🐮",
    "🐷",
    "🐸",
    "🐵",
    "🐔",
    "🐧",
    "🐦",
    "🐤",
    "🐣",
    "🐥",
    "🦆",
    "🦅",
    "🦉",
    "🦇",
    "🐺",
    "🐗",
    "🐴",
    "🦄",
    "🐝",
    "🌵",
    "🎄",
    "🌲",
    "🌳",
    "🌴",
    "🌱",
    "🌿",
    "☘️",
    "🍀",
    "🍂",
    "🍁",
    "🍄",
    "🌾",
    "💐",
    "🌹",
    "🌸",
    "🌛",
    "🌍",
    "⭐️",
    "🔥",
    "🌈",
    "🌩",
    "⛄️",
    "🎃",
    "🎄",
    "🎉",
    "🎏",
    "🎗",
    "🀄️",
    "🎭",
    "🎨",
    "🧵",
    "🪡",
    "🧶",
    "🥽",
    "🥼",
    "🦺",
    "👔",
    "👕",
    "👜",
    "👑",
]
