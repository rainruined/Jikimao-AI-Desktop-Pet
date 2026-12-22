import asyncio
from itertools import count
import json
import time
from typing import Dict, Optional, Callable

import numpy as np
from fastapi import WebSocket
from loguru import logger

from ..chat_group import ChatGroupManager
from ..chat_history_manager import store_message, pop_recent_message
from ..service_context import ServiceContext
from .group_conversation import process_group_conversation
from .single_conversation import process_single_conversation
from .conversation_utils import EMOJI_LIST, _has_meaningful_speech, verified_transcript
from .types import GroupConversationState
from .. import jikimao_audio_input
from .. import jikimao_desktop_audio
from .. import jikimao_voiceprint, mic_filter, grok_voice
from .. import jikimao_watch_memory
from ..watch_intent import watch_companion_action, watch_request
from ..desktop_controls.commands import independent_voice_command
from .watch_command import cancel_watch_stops, dispatch_watch_stop, retry_watch_stop, watch_context
from prompts import prompt_loader

_client_task_locks: Dict[str, asyncio.Lock] = {}
# 极其猫补丁：思考期续句合并（停顿想词后补说后半句、而她还没张嘴出声时，拼成完整一句）
_active_turn_states: Dict[str, dict] = {}
_recent_unspoken_turns: Dict[str, dict] = {}
_MERGE_WINDOW_SEC = 6.0
_MAX_MERGES = 2
_input_order = count(1)
# Detached recognition tasks are not conversation tasks yet. A confirmed
# owner gets priority without letting playback or an unverified voice veto a turn.
_mic_inputs: Dict[str, Dict[asyncio.Task, bool]] = {}
_manual_watch_order: Dict[str, int] = {}


def note_manual_watch_change(client_uid: str) -> None:
    # This invalidates old screen commands only after recognition. A normal
    # question or media pause remains valid across a manual share toggle.
    _manual_watch_order[client_uid] = next(_input_order)


def watch_command_superseded(client_uid: str, order: Optional[int]) -> bool:
    return order is not None and _manual_watch_order.get(client_uid, 0) > order


def owner_asr_pending(client_uid: str) -> bool:
    return any(_mic_inputs.get(client_uid, {}).values())


def clear_input_state(client_uid: str) -> None:
    """Revoke pending turns on disconnect or role change, including queued ASR."""
    from ..desktop_controls.browser_windows import invalidate_recent
    invalidate_recent()
    _client_task_locks.pop(client_uid, None)
    _manual_watch_order.pop(client_uid, None)
    cancel_watch_stops(client_uid)
    _active_turn_states.pop(client_uid, None)
    _recent_unspoken_turns.pop(client_uid, None)
    for task in _mic_inputs.pop(client_uid, {}):
        if not task.done():
            task.cancel()


def _get_client_lock(client_uid: str) -> asyncio.Lock:
    lock = _client_task_locks.get(client_uid)
    if lock is None:
        lock = asyncio.Lock()
        _client_task_locks[client_uid] = lock
    return lock


def _standalone_control(state: dict) -> bool:
    # A regular mic turn only has mem_text once transcribed. Replaying its audio
    # during the next interruption could repeat an action that already ran.
    if state.get("watch_control") or state.get("local_control"):
        return True
    line = state.get("input_text") or state.get("mem_text") or ""
    return independent_voice_command(line.partition("\n")[0], watching=True)


def _rollback_unspoken_turn(context: ServiceContext, state: dict) -> None:
    """续句合并时撤掉前半句留在 _memory 和 chat_history 里的未完残句。"""
    ref = state.get("message_ref")
    mem_txt = state.get("mem_text")
    if mem_txt and hasattr(context.agent_engine, "pop_recent_user_message"):
        context.agent_engine.pop_recent_user_message(mem_txt, **({"ref": ref} if ref else {}))
    hist_txt = state.get("history_text")
    if hist_txt and (ref or context.history_uid):
        pop_recent_message(
            conf_uid=ref[0] if ref else context.character_config.conf_uid,
            history_uid=ref[1] if ref else context.history_uid,
            role="human",
            content=hist_txt,
            message_id=ref[2] if ref else None,
        )


async def _wait_after_interrupt(task, command):
    if command == "stop_watching_screen":
        # Give cancellation one turn, without delaying revocation behind model
        # or speech cleanup that may still be waiting on a remote call.
        await asyncio.sleep(0)
        return
    # wait() treats cancellation of the old response as completion, while
    # cancellation of this caller still propagates through the pending gate.
    done, _ = await asyncio.wait((task,), timeout=1.0)
    if task in done and not task.cancelled():
        task.exception()


async def _gate_watching_mic_input(
    audio_buf: np.ndarray,
    images: Optional[list],
    client_uid: str,
    context: ServiceContext,
    websocket: WebSocket,
    current_conversation_tasks: Dict[str, Optional[asyncio.Task]],
    *,
    watching_screen: bool = True,
    voice_margin: float = 0,
    input_order: Optional[int] = None,
    received_lock: Optional[asyncio.Lock] = None,
    music_playing: bool = False,
    voice_route=...,
) -> None:
    """看番及只回应本人模式共用的声纹过滤与续句合并。

    前端看番期间不再一检测到声音就立刻打断（否则番剧台词会把她活活掐死），
    而是先把音频送到这里：先做 ~40ms 声纹判定，番剧/回声直接静默丢弃、绝不打断正在跑的对话；
    只有确认是主人开口且有有效文字时，才优雅打断旧任务（若旧任务还在思考未出声则直接续句合并）并启动新一轮对话。
    """
    lock = received_lock or _get_client_lock(client_uid)
    if _client_task_locks.get(client_uid) is not lock:
        return
    if input_order is None:
        input_order = next(_input_order)
    task = asyncio.current_task()
    pending = _mic_inputs.setdefault(client_uid, {})
    pending[task] = False
    try:
        route = grok_voice.capture(context) if voice_route is ... else voice_route
        if music_playing:
            route = None
        voice = await mic_filter.classify(audio_buf, watching=watching_screen, strict=True, margin=voice_margin)
        # The renderer can still be sharing while watch memory is disabled
        # and this utterance has no frame. That grants no loopback access.
        if voice.decision == "off" and not watching_screen and watch_context(client_uid):
            voice = await mic_filter.unregistered_without_reference()
        if _mic_inputs.get(client_uid) is not pending:
            return
        pending[task] = voice.decision == "owner"
        await mic_filter.report(websocket.send_text, voice)
        if voice.decision in ("unverified", "playback", "enrolling"):
            return
        if voice.decision == "self":
            logger.debug(
                f"🔇 看番闸门：极其猫自身回声（主人 {voice.score or 0:.2f}，自身 {voice.pet_score or 0:.2f}），静默忽略"
            )
            return
        if voice.decision == "stranger":
            logger.info(
                f"🔇 看番闸门：声纹 {voice.score or 0:.2f} < {voice.threshold or 0:.2f}（番剧/旁人声音），静默忽略不打断"
            )
            return

        unregistered_music = music_playing and voice.decision == "off"
        if (unregistered_music or route) and not mic_filter.local_recognizer(context.asr_engine):
            return
        input_text = await context.asr_engine.async_transcribe_np(audio_buf)
        if unregistered_music and input_text:
            input_text = mic_filter.addressed_during_music(input_text)
        if not _has_meaningful_speech(input_text):
            logger.debug("🔇 看番闸门：未识别出有效文字，静默忽略")
            return
        if voice.decision in ("off", "stop_only") and jikimao_voiceprint.is_text_echo(input_text):
            logger.debug(f"🔇 看番闸门：文字回声，静默忽略：{input_text}")
            return

        metadata = {}
        if route and voice.decision in ("owner", "off"):
            # Stop watching locally even if the audio service is slow or down.
            if watch_request(input_text, sharing=watching_screen or watch_context(client_uid)) != "stop_watching_screen":
                input_text = await verified_transcript(
                    route, audio_buf, input_text, voice, websocket.send_text, metadata,
                    connected=lambda: _mic_inputs.get(client_uid) is pending,
                )
                if not input_text:
                    return
            if not route.valid():
                return

        if voice.decision == "owner":
            logger.debug(f"声纹 {voice.score:.2f} ≥ {voice.threshold:.2f}，确认是主人（看番闸门放行）")

        # Keep stop/start and explicit media, folder or keyboard requests
        # separate from interrupted questions. This runs after the voice gate.
        sharing = watching_screen or watch_context(client_uid)
        attached = any(isinstance(img, dict) and img.get("source") != "screen" for img in images or ())
        if voice.decision == "stop_only":
            # No speaker or trustworthy reference, and no evidence of silence.
            # Allow a direct revocation only. Do not interpret a show's sign-off
            # as a command, close a player, or send this recording to a model.
            watch_control = watch_request(input_text, sharing=False, attached=attached)
            if watch_control != "stop_watching_screen" or watch_companion_action(input_text):
                return
        else:
            watch_control = watch_request(input_text, sharing=sharing, attached=attached,
                                          retry_stop=retry_watch_stop(client_uid))
        local_control = not attached and not watch_control and independent_voice_command(input_text, watching=sharing)
        standalone = watch_control or local_control
        pending[task] = True
        async with lock:
            if _mic_inputs.get(client_uid) is not pending or (route and not route.valid()):
                return
            merged_audio = audio_buf
            merge_count = 0
            old_task = current_conversation_tasks.get(client_uid)
            prev_state = _active_turn_states.get(client_uid)
            if watch_control and watch_command_superseded(client_uid, input_order):
                return
            newer_input = (prev_state or {}).get("input_order", 0) > input_order
            if newer_input and watch_control != "stop_watching_screen":
                return
            if watch_control:
                _manual_watch_order[client_uid] = input_order
            prepared_stop = None
            if watch_control == "stop_watching_screen":
                prepared_stop = await dispatch_watch_stop(client_uid, websocket.send_text, images)
                # A later ordinary utterance must not drop revocation. Respect
                # that newer conversation and never run an older software action.
                if voice.decision == "stop_only" or newer_input or _mic_inputs.get(client_uid) is not pending:
                    return
            now = time.time()

            if old_task and not old_task.done():
                can_merge = (
                    prev_state is not None
                    and not standalone and not _standalone_control(prev_state)
                    and not prev_state.get("has_spoken")
                    and prev_state.get("audio_buf") is not None
                    and (now - prev_state.get("started_at", 0.0)) <= _MERGE_WINDOW_SEC
                    and prev_state.get("merge_count", 0) < _MAX_MERGES
                )
                if can_merge:
                    merged_audio = jikimao_audio_input.concat_audio_clips(
                        prev_state["audio_buf"], audio_buf
                    )
                    merge_count = prev_state.get("merge_count", 0) + 1
                    prev_text = prev_state.get("input_text") or ""
                    if prev_text:
                        input_text = f"{prev_text} {input_text}".strip()
                    logger.info(
                        f"🔗 看番思考期续句合并（第 {merge_count} 次，共 {len(merged_audio) / 16000:.1f}s）"
                    )
                    old_task.cancel()
                    await _wait_after_interrupt(old_task, None)
                    _rollback_unspoken_turn(context, prev_state)
                else:
                    logger.info("🛑 主人开口，打断当前看番对话任务")
                    await handle_individual_interrupt(
                        client_uid=client_uid,
                        current_conversation_tasks=current_conversation_tasks,
                        context=context,
                        heard_response="",
                    )
                    try:
                        await websocket.send_text(
                            json.dumps(
                                {
                                    "type": "interrupt-signal",
                                    "text": "conversation-interrupted",
                                }
                            )
                        )
                    except Exception as e:
                        logger.warning(f"通知前端打断失败: {e}")
                    await _wait_after_interrupt(old_task, watch_control)

            await websocket.send_text(
                json.dumps({"type": "user-input-transcription", "text": input_text})
            )

            if _mic_inputs.get(client_uid) is not pending:
                return
            if standalone:
                _recent_unspoken_turns.pop(client_uid, None)
            turn_state = {
                "watch_control": watch_control,
                "local_control": local_control,
                "input_order": input_order,
                "audio_buf": None if music_playing else merged_audio,
                "started_at": now,
                "has_spoken": False,
                "merge_count": merge_count,
                "input_text": input_text,
            }
            if route:
                turn_state["voice_connection"] = id(route.client)
            _active_turn_states[client_uid] = turn_state

            metadata["_turn_state"] = turn_state
            if route:
                metadata["_voice_route"] = route
            if prepared_stop is not None:
                metadata["_watch_stop"] = prepared_stop
            if voice.decision == "owner":
                metadata["speaker"] = "owner"
                metadata["voice_score"] = voice.score
            # Do not forward a mixed music/voice WAV for native listening,
            # background retranscription or a later merged utterance.
            encoded = None if music_playing or grok_voice.is_xai(context) else jikimao_audio_input.audio_np_to_wav_b64(merged_audio)
            if encoded:
                metadata["user_audio_b64"], metadata["user_audio_secs"] = encoded

            session_emoji = np.random.choice(EMOJI_LIST)
            current_conversation_tasks[client_uid] = asyncio.create_task(
                process_single_conversation(
                    context=context,
                    websocket_send=websocket.send_text,
                    client_uid=client_uid,
                    user_input=input_text,
                    images=images,
                    session_emoji=session_emoji,
                    metadata=metadata,
                )
            )
    except Exception as e:
        logger.error(f"看番麦克风闸门处理出错: {e}")
    finally:
        pending.pop(task, None)
        if not pending and _mic_inputs.get(client_uid) is pending:
            _mic_inputs.pop(client_uid, None)


async def handle_conversation_trigger(
    msg_type: str,
    data: dict,
    client_uid: str,
    context: ServiceContext,
    websocket: WebSocket,
    client_contexts: Dict[str, ServiceContext],
    client_connections: Dict[str, WebSocket],
    chat_group_manager: ChatGroupManager,
    received_data_buffers: Dict[str, np.ndarray],
    current_conversation_tasks: Dict[str, Optional[asyncio.Task]],
    broadcast_to_group: Callable,
) -> Optional[asyncio.Task]:
    """Handle triggers that start a conversation"""
    if msg_type == "mic-audio-end" and "voiceEnrollment" in data:
        # Isolate the sample before screen capture, history, ASR and all group-chat paths.
        from ..voice_enrollment import enrollment
        sample = received_data_buffers[client_uid]
        received_data_buffers[client_uid] = np.array([])
        await enrollment.accept(data["voiceEnrollment"], client_uid, sample)
        return

    metadata = None
    # Assign sequence at receipt, before dispatching a detached recognition task.
    order = None if msg_type == "ai-speak-signal" else next(_input_order)
    if order is not None and data.get("staleWatch") is True:
        # A manual toggle can win before the renderer finishes capturing the
        # input image. Invalidate screen controls only, not ordinary chat or
        # media controls. This hint cannot grant any access.
        note_manual_watch_change(client_uid)

    images = data.get("images")
    has_screen_img = any(
        isinstance(img, dict) and img.get("source") == "screen" for img in (images or [])
    )
    watching_screen = has_screen_img or jikimao_watch_memory.is_watching(client_uid)
    # A delayed screenshot still needs microphone echo filtering, but cannot
    # start loopback recording. Only an active desktop share renews that lease.

    group = chat_group_manager.get_client_group(client_uid)
    is_group = bool(group and len(group.members) > 1)

    # Only actual watch state allows use of the existing playback reference.
    # The microphone-only option never grants access to screen or desktop audio.
    has_music = data.get("musicPlaying") is True
    music_playing = not watching_screen and has_music
    protect_mic = music_playing or watching_screen or data.get("ownerOnly") is True
    if msg_type == "mic-audio-end" and protect_mic and not is_group:
        audio_buf = received_data_buffers[client_uid]
        received_data_buffers[client_uid] = np.array([])
        if len(audio_buf) == 0:
            return
        asyncio.create_task(
            _gate_watching_mic_input(
                audio_buf=audio_buf,
                watching_screen=watching_screen,
                voice_margin=data.get("voiceMargin", 0),
                music_playing=music_playing,
                # Screen sharing keeps its stricter echo filter even when
                # music is active. Neither path may upload a mixed recording.
                voice_route=None if has_music else grok_voice.capture(context),
                input_order=order,
                received_lock=_get_client_lock(client_uid),
                images=images,
                client_uid=client_uid,
                context=context,
                websocket=websocket,
                current_conversation_tasks=current_conversation_tasks,
            )
        )
        return

    if msg_type == "ai-speak-signal":
        # 极其猫补丁：当前已有对话在跑时，不覆盖、不强插主动发言
        if not is_group:
            existing = current_conversation_tasks.get(client_uid)
            if owner_asr_pending(client_uid) or (existing and not existing.done()):
                logger.debug("Skipped ai-speak-signal: conversation already active")
                return
        try:
            # Get proactive speak prompt from config
            prompt_name = "proactive_speak_prompt"
            prompt_file = context.system_config.tool_prompts.get(prompt_name)
            # 极其猫补丁：带着屏幕截图的主动发言 = 正在一起看番，让她点评画面而不是找话题
            if has_screen_img or watching_screen:
                prompt_file = "jikimao_watch_prompt"
            if prompt_file:
                user_input = prompt_loader.load_util(prompt_file)
            else:
                logger.warning("Proactive speak prompt not configured, using default")
                user_input = "Please say something."
        except Exception as e:
            logger.error(f"Error loading proactive speak prompt: {e}")
            user_input = "Please say something."

        # Add metadata to indicate this is a proactive speak request
        # that should be skipped in both memory and history
        metadata = {
            "proactive_speak": True,
            "watching_screen": bool(watching_screen or has_screen_img),
            "skip_memory": True,  # Skip storing in AI's internal memory
            "skip_history": True,  # Skip storing in local conversation history
        }
        if watching_screen:
            hook = jikimao_watch_memory.pop_pending_hook(client_uid)
            if hook:
                metadata["watch_hook"] = hook
            # 兜底：如果没带截图但缓存里有最新看番帧，补上它
            if not has_screen_img:
                fallback = jikimao_watch_memory.latest_frame(client_uid)
                if fallback:
                    images = list(images or []) + [
                        {"source": "screen", "data": fallback, "mime_type": "image/jpeg"}
                    ]

        await websocket.send_text(
            json.dumps(
                {
                    "type": "full-text",
                    "text": "AI wants to speak something...",
                }
            )
        )
    elif msg_type == "text-input":
        user_input = data.get("text", "")
        _recent_unspoken_turns.pop(client_uid, None)
    else:  # mic-audio-end (非看番 / 群聊模式)
        route = None if is_group else grok_voice.capture(context)
        user_input = received_data_buffers[client_uid]
        received_data_buffers[client_uid] = np.array([])
        if not len(user_input):
            return
        # 极其猫补丁：平时聊天时如果刚在思考期被打断（还没出声），6 秒内补说的后半句自动合并成完整一句
        prev_unspoken = _recent_unspoken_turns.pop(client_uid, None)
        if prev_unspoken and (route or prev_unspoken.get("voice_connection")):
            # Do not send a previous or unverified recording a second time.
            # Only a finished transcript from this same connection can carry over.
            if (not route or prev_unspoken.get("voice_connection") != id(route.client)
                    or not prev_unspoken.get("input_text")):
                prev_unspoken = None
        merge_count = 0
        if (
            not is_group
            and isinstance(user_input, np.ndarray)
            and len(user_input) > 0
            and prev_unspoken
            and (time.time() - prev_unspoken.get("ts", 0.0)) <= _MERGE_WINDOW_SEC
            and prev_unspoken.get("merge_count", 0) < _MAX_MERGES
        ):
            # For the normal microphone path we have not transcribed this segment
            # yet. Inspect it on its own before splicing an interrupted question
            # in front of a control command. The normal speaker check still runs.
            if route and not mic_filter.local_recognizer(context.asr_engine):
                return
            latest = await context.asr_engine.async_transcribe_np(user_input)
            if not _has_meaningful_speech(latest):
                # A VAD misfire must not replay the previous turn as new speech.
                return
            sharing = watch_context(client_uid)
            attached = any(isinstance(img, dict) and img.get("source") != "screen" for img in images or ())
            if watch_request(latest, sharing=sharing, attached=attached, retry_stop=retry_watch_stop(client_uid)) or (
                not attached and independent_voice_command(latest, watching=sharing)
            ):
                metadata = {"_local_watch_transcript": latest}
            elif route:
                metadata = {"_local_watch_transcript": latest, "_voice_prefix": prev_unspoken["input_text"]}
                merge_count = prev_unspoken.get("merge_count", 0) + 1
            else:
                user_input = jikimao_audio_input.concat_audio_clips(
                    prev_unspoken["audio_buf"], user_input
                )
                merge_count = prev_unspoken.get("merge_count", 0) + 1
                logger.info(
                    f"🔗 思考期续句合并（第 {merge_count} 次，合并后 {len(user_input) / 16000:.1f}s）"
                )
        if not is_group and isinstance(user_input, np.ndarray) and len(user_input) > 0:
            turn_state = {
                "audio_buf": user_input,
                "input_order": order,
                "started_at": time.time(),
                "has_spoken": False,
                "merge_count": merge_count,
            }
            _active_turn_states[client_uid] = turn_state
            if route:
                turn_state["voice_connection"] = id(route.client)
            metadata = dict(metadata) if metadata else {}
            metadata["_turn_state"] = turn_state
            metadata["_voice_route"] = route

    session_emoji = np.random.choice(EMOJI_LIST)

    if is_group:
        # Use group_id as task key for group conversations
        task_key = group.group_id
        if (
            task_key not in current_conversation_tasks
            or current_conversation_tasks[task_key].done()
        ):
            logger.info(f"Starting new group conversation for {task_key}")

            current_conversation_tasks[task_key] = asyncio.create_task(
                process_group_conversation(
                    client_contexts=client_contexts,
                    client_connections=client_connections,
                    broadcast_func=broadcast_to_group,
                    group_members=group.members,
                    initiator_client_uid=client_uid,
                    user_input=user_input,
                    images=images,
                    session_emoji=session_emoji,
                    metadata=metadata,
                )
            )
    else:
        # Use client_uid as task key for individual conversations
        lock = _get_client_lock(client_uid)
        async with lock:
            old_task = current_conversation_tasks.get(client_uid)
            if msg_type == "ai-speak-signal":
                # A user turn, stop or outfit change can win while the socket
                # is awaiting a send. Never replace it with a late comment.
                active = jikimao_watch_memory.active_comment(client_uid, data.get("token"))
                if not active or owner_asr_pending(client_uid) or (old_task and not old_task.done()):
                    return
            if msg_type == "text-input":
                attached = any(isinstance(img, dict) and img.get("source") != "screen" for img in images or ())
                command = watch_request(user_input, attached=attached,
                                        sharing=watching_screen or watch_context(client_uid),
                                        retry_stop=retry_watch_stop(client_uid))
                if command and watch_command_superseded(client_uid, order):
                    return
                if command:
                    _manual_watch_order[client_uid] = order
                    if command == "stop_watching_screen":
                        prepared = await dispatch_watch_stop(client_uid, websocket.send_text, images)
                        if _client_task_locks.get(client_uid) is not lock:
                            return
                        metadata = {"_watch_stop": prepared}
            if old_task and not old_task.done() and msg_type == "text-input":
                await handle_individual_interrupt(
                    client_uid=client_uid,
                    current_conversation_tasks=current_conversation_tasks,
                    context=context,
                    heard_response="",
                )
                try:
                    await websocket.send_text(
                        json.dumps(
                            {
                                "type": "interrupt-signal",
                                "text": "conversation-interrupted",
                            }
                        )
                    )
                except Exception:
                    pass
                await _wait_after_interrupt(old_task, command)

            if msg_type != "mic-audio-end":
                # Automatic speech needs a fresh state for interruption, but must
                # preserve the last manual input's order without claiming a new one.
                previous = _active_turn_states.get(client_uid, {})
                _active_turn_states[client_uid] = {
                    "audio_buf": None,
                    "input_order": previous.get("input_order", 0) if order is None else order,
                    "automatic": order is None,
                    "started_at": time.time(),
                    "has_spoken": False,
                    "merge_count": 0,
                }
                metadata = dict(metadata) if metadata else {}
                metadata["_turn_state"] = _active_turn_states[client_uid]

            current_conversation_tasks[client_uid] = asyncio.create_task(
                process_single_conversation(
                    context=context,
                    websocket_send=websocket.send_text,
                    client_uid=client_uid,
                    user_input=user_input,
                    images=images,
                    session_emoji=session_emoji,
                    metadata=metadata,
                )
            )
            if msg_type == "ai-speak-signal":
                return current_conversation_tasks[client_uid]


async def handle_individual_interrupt(
    client_uid: str,
    current_conversation_tasks: Dict[str, Optional[asyncio.Task]],
    context: ServiceContext,
    heard_response: str,
):
    jikimao_voiceprint.note_pet_interrupted()
    jikimao_desktop_audio.note_pet_interrupted()
    heard_clean = (heard_response or "").strip()
    state = _active_turn_states.get(client_uid)
    unspoken_voice_interrupt = (
        state is not None
        and not state.get("has_spoken")
        and not _standalone_control(state)
        and state.get("audio_buf") is not None
        and not heard_clean
    )
    if unspoken_voice_interrupt:
        # 极其猫补丁：还在思考没出声就被续说打断 → 暂存前半句原声等待 6 秒内续句合并，并撤掉半截文本
        _recent_unspoken_turns[client_uid] = {
            "audio_buf": state["audio_buf"],
            "voice_connection": state.get("voice_connection"),
            "input_text": state.get("input_text"),
            "ts": time.time(),
            "merge_count": state.get("merge_count", 0),
        }
        _rollback_unspoken_turn(context, state)

    if client_uid in current_conversation_tasks:
        task = current_conversation_tasks[client_uid]
        if task and not task.done():
            task.cancel()
            logger.info("🛑 Conversation task was successfully interrupted")

        if state and state.get("automatic"):
            # This disposable turn never added a user/assistant pair. Recording
            # its partial reply would overwrite the previous real assistant turn.
            return

        clip_turn = bool(state and state.get("watch_clip"))
        if not unspoken_voice_interrupt and not clip_turn:
            try:
                context.agent_engine.handle_interrupt(heard_response)
            except Exception as e:
                logger.error(f"Error handling interrupt: {e}")

        # 极其猫补丁：还没说出任何内容就被打断时，不往聊天记录里刷空记录
        if context.history_uid and heard_clean:
            store_message(
                conf_uid=context.character_config.conf_uid,
                history_uid=context.history_uid,
                role="ai",
                content=heard_response,
                name=context.character_config.character_name,
                avatar=context.character_config.avatar, watch_clip=clip_turn,
            )
            store_message(
                conf_uid=context.character_config.conf_uid,
                history_uid=context.history_uid,
                role="system",
                content="[Interrupted by user]",
            )


async def handle_group_interrupt(
    group_id: str,
    heard_response: str,
    current_conversation_tasks: Dict[str, Optional[asyncio.Task]],
    chat_group_manager: ChatGroupManager,
    client_contexts: Dict[str, ServiceContext],
    broadcast_to_group: Callable,
) -> None:
    """Handles interruption for a group conversation"""
    task = current_conversation_tasks.get(group_id)
    if not task or task.done():
        return

    # Get state and speaker info before cancellation
    state = GroupConversationState.get_state(group_id)
    current_speaker_uid = state.current_speaker_uid if state else None

    # Get context from current speaker
    context = None
    group = chat_group_manager.get_group_by_id(group_id)
    if current_speaker_uid:
        context = client_contexts.get(current_speaker_uid)
        logger.info(f"Found current speaker context for {current_speaker_uid}")
    if not context and group and group.members:
        logger.warning(f"No context found for group {group_id}, using first member")
        context = client_contexts.get(next(iter(group.members)))

    # Now cancel the task
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        logger.info(f"🛑 Group conversation {group_id} cancelled successfully.")

    current_conversation_tasks.pop(group_id, None)
    GroupConversationState.remove_state(group_id)  # Clean up state after we've used it

    # Store messages with speaker info
    if context and group:
        for member_uid in group.members:
            if member_uid in client_contexts:
                try:
                    member_ctx = client_contexts[member_uid]
                    member_ctx.agent_engine.handle_interrupt(heard_response)
                    store_message(
                        conf_uid=member_ctx.character_config.conf_uid,
                        history_uid=member_ctx.history_uid,
                        role="ai",
                        content=heard_response,
                        name=context.character_config.character_name,
                        avatar=context.character_config.avatar,
                    )
                    store_message(
                        conf_uid=member_ctx.character_config.conf_uid,
                        history_uid=member_ctx.history_uid,
                        role="system",
                        content="[Interrupted by user]",
                    )
                except Exception as e:
                    logger.error(f"Error handling interrupt for {member_uid}: {e}")

    await broadcast_to_group(
        list(group.members),
        {
            "type": "interrupt-signal",
            "text": "conversation-interrupted",
        },
    )
