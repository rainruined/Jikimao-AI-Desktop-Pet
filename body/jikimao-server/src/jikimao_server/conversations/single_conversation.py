import html
from typing import Union, List, Dict, Any, Optional
import asyncio
import json
import random
import urllib.parse
from loguru import logger
import numpy as np

from .conversation_utils import (
    create_batch_input,
    process_agent_output,
    send_conversation_start_signals,
    process_user_input,
    finalize_conversation_turn,
    cleanup_conversation,
    EMOJI_LIST,
)
from .types import WebSocketSend
from .watch_command import WatchControl, apply_watch_command, clear_watch_context, retry_watch_stop, watch_context
from .tts_manager import TTSTaskManager
from ..chat_history_manager import store_message
from .. import jikimao_audio_input, grok_voice
from .. import jikimao_watch_memory
from .. import jikimao_idle_peek
from ..watch_intent import watch_companion_action
from .. import jikimao_reminders, companion_images, companion_tools
from ..service_context import ServiceContext
from ..backend_api import desktop_key_missing
from ..conversation_language import current_language, language_pair, language_turn
from ..desktop_preview import preview_reply, preview_speech
from ..local_reply_language import append_caption, local_reply, receipt_rows
from ..memory_scope import DEFAULT_ROLE, current_role
from ..owner_identity import DEFAULT_ADDRESS, owner_address

# Import necessary types from agent outputs
from ..agent.output_types import Actions, SentenceOutput, AudioOutput, DisplayText
from ..agent.desktop_answer import ACTIONS as DESKTOP_ACTIONS
from ..jikimao_tts_prefetch import spoken_line

# 极其猫补丁：模型偶尔不说话就直接调工具（生图 / 搜索要等好几秒，桌宠会像卡住）。
# 这时由后端先替她说一句。人设里也要求她自己先说，这里只是兜底。
_TOOL_FILLERS = {
    "generate_image": [
        ("いま描くにゃ、ちょっと待っててにゃ！", "马上画，稍等一下喵！"),
        ("よーし、描いてくるにゃ！", "好，我去画啦喵！"),
    ],
    "web_search": [
        ("ちょっと調べてくるにゃ…", "我去查一下喵…"),
        ("うーん、調べてみるにゃ！", "嗯…我查查看喵！"),
    ],
    "search_web": [("ブラウザで探すにゃ！", "我用浏览器搜一下喵！")],
    "read_webpage": [("ページを読んでくるにゃ…", "我去看看这个网页写啥了喵…")],
    "open_url": [("開くにゃ！", "这就打开喵！")],
    "lookup_anime_characters": [("キャラの情報を確認してくるにゃ！", "我查一下角色信息对上号喵！")],
    "check_anime_reviews": [("BangumiとMALの感想を見てくるにゃ！", "我去看看 Bangumi 和 MAL 上的评价喵！")],
    "open_app": [("開くにゃ！", "这就打开喵！")],
    "start_watching_screen": [
        ("いっしょに見るにゃ！", "一起看喵！"),
        ("どれどれ、とっても見たいにゃ！", "哪个哪个，极其想看喵！"),
        ("わーい、となりで見るにゃ！", "好耶，我坐旁边一起看喵！"),
    ],
    "stop_watching_screen": [("はーい、見るのおしまいにゃ", "好～不看了喵")],
}


async def _say_before_tool(context, tts_manager, websocket_send, tool_name: str) -> bool:
    lines = _TOOL_FILLERS.get(tool_name)
    if not lines:
        return False
    language = current_language()
    pair = language_pair(language)
    if pair or current_role() != DEFAULT_ROLE:
        # Keep both captions equivalent, including for a non-cat character.
        wait = {"ja": "ちょっと待ってね。", "zh": "稍等一下。", "en": "Just a moment!", "ko": "잠시만 기다려 주세요!"}
        rows = pair or (("ja", "zh") if language == "default" else (language,))
        line = "\n".join(wait[code] for code in rows)
    else:
        ja, zh = random.choice(lines)
        line = {"zh": zh, "ja": ja, "en": "Just a moment!", "ko": "잠시만 기다려 주세요!"}.get(
            language, ja + "\n" + zh)
    await tts_manager.speak(
        tts_text=spoken_line(line),
        display_text=DisplayText(
            text=line,
            name=context.character_config.character_name,
            avatar=context.character_config.avatar,
        ),
        actions=None,
        live2d_model=context.live2d_model,
        tts_engine=context.tts_engine,
        websocket_send=websocket_send,
    )
    logger.info("工具执行前已发送等候提示")
    return True


async def _push_image(context, tts_manager, websocket_send, name: str) -> None:
    """极其猫补丁：把图片当成一句「无声的台词」放进语音队列。

    前端仅从静音消息中识别格式固定、指向本机图库的图片标签。
    走 tts_manager 而不是直接发，是为了和她说的话保持先后顺序。"""
    host = str(context.system_config.host or "127.0.0.1")
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    url = "http://%s:%s/generated-images/%s" % (
        host,
        context.system_config.port,
        urllib.parse.quote(name),
    )
    tag = '<img class="jikimao-img" src="%s" alt="%s">' % (
        html.escape(url, quote=True),
        html.escape(name, quote=True),
    )
    await tts_manager.speak(
        tts_text="",
        display_text=DisplayText(
            text=tag,
            name=context.character_config.character_name,
            avatar=context.character_config.avatar,
        ),
        actions=None,
        live2d_model=context.live2d_model,
        tts_engine=context.tts_engine,
        websocket_send=websocket_send,
    )
    logger.info(f"图片已放进对话: {name}")


async def _store_input(*, rollback_on_cancel=False, **record):
    # An old JSON file can take time to migrate. Thread cancellation does not
    # undo its transaction, so withdraw the exact unfinished voice row afterwards.
    job = asyncio.create_task(asyncio.to_thread(store_message, **record))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        if rollback_on_cancel:
            from ..chat_history_manager import pop_recent_message
            mid = await job
            if mid:
                await asyncio.to_thread(
                    pop_recent_message, record["conf_uid"], record["history_uid"],
                    "human", record["content"], message_id=mid,
                )
        raise


def _stop_reply(metadata):
    """Report actual track acknowledgement even when the model is unavailable."""
    status = metadata.get("watch_command")
    if status == "stopped":
        return "画面共有を切ったよ。もう見えてないにゃ。", "屏幕共享关好了，我已经看不到了喵。"
    if status == "stop_failed":
        return "画面共有の停止を送れなかったよ。手動で切ってね。", "关闭请求没能发出去，请手动关一下屏幕共享。"
    return "停止を頼んだけど、まだ確認できてないよ。", "已经请求停止，还没确认屏幕共享是否关闭。"


def _localized(pair):
    """Local actions have already run. Never re-submit them for translation."""
    language = current_language()
    if current_role() != DEFAULT_ROLE and language in ("default", "ja", "zh"):
        ja, zh = receipt_rows(*pair, ("ja", "zh"))
        if language == "default":
            return ja, zh
        return (ja if language == "ja" else zh), ""
    if language == "default":
        return pair
    if languages := language_pair(language):
        return receipt_rows(*pair, languages)
    return local_reply(*pair, language), ""


def _stop_with_player(metadata, player):
    """Report both effects on each line, using the punctuation of that row."""
    stopped = _localized(_stop_reply(metadata))
    result = player or _localized(("プレーヤーは操作できなかったよ。", "这次未能操作播放器。"))
    language = current_language()
    first, second = language_pair(language) or (language, "")
    return (append_caption(stopped[0], result[0], first),
            append_caption(stopped[1], result[1], second))


def _speaker_name(context):
    if current_role() != DEFAULT_ROLE:
        return owner_address().identity.address_as or "User"
    name = context.character_config.human_name
    if current_language() != "default" and name == DEFAULT_ADDRESS:
        return owner_address().identity.address_as or name
    return name


def _caption(rows):
    """Keep empty slots in explicit pairs so speech and history retain their order."""
    return "\n".join(rows) if rows[1] or language_pair(current_language()) else rows[0]


async def _local_reply(context, text, pair, metadata, *, question="", preview=False, preview_voice=None):
    """The action already ran. Use the regular caption, speech and history path once."""
    first, second = pair
    display = _caption(pair)
    if preview:
        # First-run examples never enter chat context or generate tool receipts.
        yield SentenceOutput(DisplayText(display), preview_speech(pair, preview_voice), Actions())
        return
    remember = getattr(context.agent_engine, "remember_local_reply", None)
    if metadata.get("skip_memory"):
        remember = None
    # Candidate names are local UI only. Speech and model context use the
    # generic clarification and never receive directory listings.
    choices = companion_tools.local_choice_labels(getattr(context, "mcp_client", None))
    subtitle = display + (" " + choices if choices else "")
    if choices or not question:
        if remember:
            remember(text, first, second, ref=metadata.get("_message_ref"))
        yield SentenceOutput(DisplayText(subtitle), spoken_line(display), Actions())
        return

    # Announce the result immediately. The next stream answers just the other
    # question, with no action tools, candidate names, image or original WAV.
    reserve = getattr(context.agent_engine, "begin_local_reply", None)
    if remember and reserve:
        reserve(text, ref=metadata.get("_message_ref"))
    yield SentenceOutput(DisplayText(subtitle), spoken_line(display), Actions())
    batch = create_batch_input(question, None, _speaker_name(context), {
        "client_uid": metadata.get("client_uid"), "_local_answer": True,
        "_message_ref": metadata.get("_message_ref"), "skip_memory": bool(metadata.get("skip_memory")),
    })
    continuation = []
    try:
        async for item in context.agent_engine.chat(batch):
            if isinstance(item, (SentenceOutput, AudioOutput)) and item.display_text.text:
                continuation.append(item.display_text.text)
                yield item
    except Exception as exc:
        logger.warning("操作后的对话暂时不可用 ({})", type(exc).__name__)
    if not continuation:
        line = _caption(_localized(("質問のほうは、今は答えられなかったよ。", "后面那个问题，我暂时没能答上来。")))
        continuation.append(line)
        yield SentenceOutput(DisplayText(line), spoken_line(line), Actions())
    if remember:
        remember(text, first, second, ref=metadata.get("_message_ref"), continuation=continuation)


async def process_single_conversation(
    context: ServiceContext,
    websocket_send: WebSocketSend,
    client_uid: str,
    user_input: Union[str, np.ndarray],
    images: Optional[List[Dict[str, Any]]] = None,
    session_emoji: str = np.random.choice(EMOJI_LIST),
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    # Timer-initiated calls may run outside the socket handler's role context.
    from ..task_budget import automatic_turn
    from ..performance import conversation
    manager = TTSTaskManager()
    timing = conversation(audio_input=not isinstance(user_input, str) or bool((metadata or {}).get("_voice_route")),
                          enabled=not (metadata or {}).get("proactive_speak"))
    with language_turn(context.character_config.conf_uid) as language, timing:
        kind = None
        if metadata and metadata.get("proactive_speak"):
            if metadata.get("idle_peek"):
                kind = "peek"
            elif metadata.get("watch_hook") or metadata.get("watching_screen") or jikimao_watch_memory.is_watching(client_uid):
                kind = "watch"
        with automatic_turn(kind), manager.turn(
            context.tts_engine, translate=bool(context.translate_engine and language == "default"),
            request_text=user_input if isinstance(user_input, str) and not (metadata or {}).get("proactive_speak") else None,
        ):
            return await _run_single_turn(
                manager, context, websocket_send, client_uid, user_input, images, session_emoji, metadata
            )


async def _run_single_turn(
    tts_manager: TTSTaskManager,
    context: ServiceContext,
    websocket_send: WebSocketSend,
    client_uid: str,
    user_input: Union[str, np.ndarray],
    images: Optional[List[Dict[str, Any]]] = None,
    session_emoji: str = np.random.choice(EMOJI_LIST),
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """Process a single-user conversation turn

    Args:
        context: Service context containing all configurations and engines
        websocket_send: WebSocket send function
        client_uid: Client unique identifier
        user_input: Text or audio input from user
        images: Optional list of image data
        session_emoji: Emoji identifier for the conversation
        metadata: Optional metadata for special processing flags

    Returns:
        str: Complete response text
    """
    full_response = ""  # Initialize full_response here
    spoke_since_tool = False  # 极其猫补丁：上次工具之后她有没有说过话（见 _say_before_tool）

    try:
        # Send initial signals
        await send_conversation_start_signals(websocket_send)
        logger.info(f"New Conversation Chain {session_emoji} started!")

        # Process user input
        metadata = dict(metadata) if metadata else {}
        # A gated microphone can arrive as a transcript, including during music.
        submitted_text = isinstance(user_input, str) and not (
            "_voice_route" in metadata or "user_audio_b64" in metadata or "voice_score" in metadata
        )
        route = metadata.pop("_voice_route", None) if "_voice_route" in metadata else (
            grok_voice.capture(context) if isinstance(user_input, np.ndarray) else None)
        xai = grok_voice.is_xai(context)
        metadata["client_uid"] = client_uid
        metadata.pop("_watch_companion_action", None)
        prepared_stop = metadata.pop("_watch_stop", None)
        if not isinstance(prepared_stop, asyncio.Task):
            prepared_stop = None
        watching_screen = any(
            isinstance(img, dict) and img.get("source") == "screen"
            for img in (images or [])
        ) or jikimao_watch_memory.is_watching(client_uid)
        input_text = await process_user_input(
            user_input,
            context.asr_engine,
            websocket_send,
            watching_screen=watching_screen,
            metadata=metadata,
            voice_route=route,
        )
        if route and not route.valid():
            input_text = None
        if xai or route:
            # Do not queue a Gemini WAV backfill, even if the role switches service.
            metadata.pop("user_audio_b64", None)
            metadata.pop("user_audio_secs", None)
        if input_text is None:
            # 极其猫补丁：她自己的回声、或看屏幕时的视频串音、或非主人的无文字杂音 → 安静结束，不进聊天记录
            await finalize_conversation_turn(
                tts_manager=tts_manager,
                websocket_send=websocket_send,
                client_uid=client_uid,
            )
            return ""
        is_stranger = metadata.get("speaker") == "stranger"
        speaker_name = "别人" if is_stranger else _speaker_name(context)
        if not metadata.get("proactive_speak"):
            jikimao_watch_memory.note_conversation_activity(client_uid)
        jikimao_idle_peek.note_activity(client_uid)
        if not is_stranger and not metadata.get("proactive_speak"):
            jikimao_reminders.bump_owner_turn()

        # A direct watch command is local. It must not depend on model choice,
        # tool availability or the first token of the answer.
        skip_history = is_stranger or bool(metadata.get("skip_history"))
        remember_dialogue = not (
            is_stranger or skip_history or metadata.get("proactive_speak") or metadata.get("skip_memory")
            or metadata.get("idle_peek") or metadata.get("watch_hook")
        )
        attached = any(item.get("source") != "screen" for item in images or () if isinstance(item, dict))
        command = companion_tools.watch_request(
            input_text, attached=attached,
            sharing=prepared_stop is not None or watching_screen or watch_context(client_uid),
            retry_stop=retry_watch_stop(client_uid),
        ) if remember_dialogue else None
        control = None
        if remember_dialogue and not command and not attached:
            control = WatchControl(client_uid, websocket_send, images, metadata)
        if command:
            if isinstance(metadata.get("_turn_state"), dict):
                # An ordinary (ungated) mic turn can still be in ASR when
                # the owner clicks the share switch. Do not undo that choice.
                from .conversation_handler import watch_command_superseded
                if watch_command_superseded(client_uid, metadata["_turn_state"].get("input_order")):
                    await finalize_conversation_turn(tts_manager, websocket_send, client_uid)
                    return ""
                metadata["_turn_state"]["watch_control"] = command
            if command == "stop_watching_screen" and prepared_stop is not None:
                status, images = await asyncio.shield(prepared_stop)
            else:
                status, images = await apply_watch_command(command, client_uid, websocket_send, images)
            if (command == "stop_watching_screen" and isinstance(metadata.get("_turn_state"), dict)
                    and watch_command_superseded(client_uid, metadata["_turn_state"].get("input_order"))):
                # The owner reopened while the driver acknowledged the prior
                # close. Do not announce a stale result or act on the player.
                await finalize_conversation_turn(tts_manager, websocket_send, client_uid)
                return ""
            metadata["watch_command"] = status
            if command == "stop_watching_screen" and status in ("stopped", "stopping") and not attached:
                action = watch_companion_action(input_text)
                if action:
                    metadata["_watch_companion_action"] = action
            watching_screen = status == "visible" or jikimao_watch_memory.is_shared(client_uid)
            metadata["watching_screen"] = watching_screen

        # Keep screen chatter in the raw gallery and current viewing thread,
        # without making it a habit, a diary entry or future model context.
        clip_turn = bool(remember_dialogue and not command and not attached
                         and jikimao_watch_memory.clip_turn(client_uid, input_text))
        if clip_turn:
            metadata["skip_memory"] = True
        # Create batch input
        batch_input = create_batch_input(
            input_text=input_text,
            images=images,
            from_name=speaker_name,
            metadata=metadata,
        )

        watch_turn = jikimao_watch_memory.segment_token(client_uid)
        stored_history_text = f"（別人の声）{input_text}" if is_stranger else input_text
        history_role, history_uid = context.character_config.conf_uid, context.history_uid
        preview = (remember_dialogue and not command and current_role() == history_role
                   and desktop_key_missing(history_role, getattr(context.agent_engine, "_llm", None)))
        metadata.pop("_message_ref", None)
        turn_state = metadata.get("_turn_state")

        async def record_input():
            if remember_dialogue:
                jikimao_watch_memory.note_dialogue(client_uid, "user", input_text)
            mid = None
            if history_uid and not skip_history:
                mid = await _store_input(
                    rollback_on_cancel=bool(metadata.get("user_audio_b64") or route) or not isinstance(user_input, str),
                    conf_uid=history_role,
                    history_uid=history_uid,
                    role="human",
                    content=stored_history_text,
                    name=speaker_name, watch_clip=clip_turn,
                )
            if type(mid) is int:
                metadata["_message_ref"] = (history_role, history_uid, mid)
            if isinstance(turn_state, dict):
                turn_state["watch_clip"] = clip_turn
                turn_state["message_ref"] = metadata.get("_message_ref")
                turn_state["history_text"] = stored_history_text if mid else None
                turn_state["mem_text"] = (
                    f"{stored_history_text}\n\n[User has also provided images]"
                    if images
                    else stored_history_text
                )
            return mid

        # Only a possible preview defers recording. Local actions still get a
        # normal history pair and reference, while examples leave no orphan row.
        message_id = None if preview else await record_input()
        backfill_scheduled = False

        if skip_history:
            logger.debug("Skipping storing user input to history (proactive speak)")

        logger.debug("Received a conversation turn")
        # 极其猫补丁：提到看图就直推最近一张，不依赖模型是否调用工具（别人说话时不推主人的图）
        shown = set()
        if remember_dialogue and not command and companion_tools.wants_last_image(input_text):
            try:
                _newest = await asyncio.to_thread(companion_images.latest_image_name)
                if _newest:
                    await _push_image(context, tts_manager, websocket_send, _newest)
                    shown.add(_newest)
                else:
                    logger.info("看图请求：还没有任何生成的图片")
            except Exception as _e:
                logger.warning(f"推送图片失败: {_e}")

        if images:
            logger.info(f"With {len(images)} images")

        try:
            # Only the verified stop handler can attach one named player-close
            # clause. Keep it independent of permission to share the screen.
            companion = metadata.get("_watch_companion_action") if command == "stop_watching_screen" else None
            enabled = remember_dialogue and (not command or bool(companion))
            with companion_tools.owner_turn(
                context, companion or input_text, enabled, client_uid=client_uid, watch_control=control,
                allow_remember=not clip_turn, wav=metadata.get("user_audio_b64") or "",
                watching=watching_screen or bool(images), attached=attached,
                direct_player_close=bool(companion),
                # Local speech correction does not require a cloud-ready WAV.
                audio=(not isinstance(user_input, str) or bool(metadata.get("user_audio_b64"))
                       or (isinstance(turn_state, dict) and turn_state.get("audio_buf") is not None)),
            ):
                pair = None
                question = ""
                if enabled and not attached:
                    if not command:
                        from ..time_answer import clock_reply
                        pair = clock_reply(input_text)
                    if not pair:
                        client = getattr(context, "mcp_client", None)
                        # A background OS call can outlive cancellation. Don't
                        # splice this recording into the next utterance while
                        # dispatch is in progress, even for a fuzzy match.
                        protect = isinstance(turn_state, dict) and not turn_state.get("local_control")
                        if protect:
                            turn_state["local_control"] = True
                        try:
                            pair = await companion_tools.direct_local_action(client)
                        except Exception as exc:
                            # The OS may already have received the request. A
                            # retry through chat could repeat the side effect.
                            logger.warning("本次操作结果无法确认 ({})", type(exc).__name__)
                            pair = ("結果が確認できないよ。画面を見てみてね。", "我没能确认操作结果，请看一下窗口。")
                        if not pair and protect:
                            turn_state["local_control"] = False
                        if pair and not command:
                            question = companion_tools.followup_question(client)
                if pair:
                    pair = _localized(pair)
                if command == "stop_watching_screen":
                    pair = _stop_with_player(metadata, pair) if companion else _localized(_stop_reply(metadata))
                preview_voice = None
                if preview:
                    if pair:
                        preview = False
                        question = ""  # No connected model for a separate follow-up.
                        message_id = await record_input()
                    else:
                        pair = preview_reply(input_text, current_language(), attachment=attached)
                        if submitted_text and (turn_state is None or (
                                isinstance(turn_state, dict) and turn_state.get("automatic") is False)):
                            preview_voice = tts_manager.turn_voice
                        skip_history = True
                        remember_dialogue = False
                agent_output_stream = (
                    _local_reply(context, input_text, pair, metadata, question=question,
                                 preview=preview, preview_voice=preview_voice)
                    if pair else context.agent_engine.chat(batch_input)
                )

                async for output_item in agent_output_stream:
                    if (
                        isinstance(output_item, dict)
                        and output_item.get("type") == "tool_call_status"
                    ):
                        # 极其猫补丁：工具开跑前她一句都没说 → 后端替她说一句，别让桌宠干等着
                        _status = output_item.get("status")
                        if (isinstance(turn_state, dict) and _status == "running"
                                and output_item.get("tool_name") in DESKTOP_ACTIONS):
                            turn_state["local_control"] = True
                        if (_status == "running" and not spoke_since_tool
                                and output_item.get("tool_name") not in companion_tools.WATCH):
                            try:
                                if await _say_before_tool(
                                    context, tts_manager, websocket_send, output_item.get("tool_name", "")
                                ):
                                    spoke_since_tool = True
                                    if isinstance(turn_state, dict):
                                        turn_state["has_spoken"] = True
                            except Exception as _e:
                                logger.warning(f"调工具前补一句失败: {_e}")
                        elif _status in ("completed", "error"):
                            spoke_since_tool = False

                        # Handle tool status event: send WebSocket message
                        from ..tool_policy import RULES as tool_rules
                        rule = tool_rules.get(output_item.get("tool_name"))
                        if rule is not None:
                            output_item["tool_label"] = rule.title
                        output_item["name"] = context.character_config.character_name
                        logger.debug("Tool status {} {}", output_item.get("tool_name"), _status)

                        await websocket_send(json.dumps(output_item))

                        # 极其猫补丁：生图工具跑完后，把图片放进对话（窗口模式进聊天框，Pet Mode 进漫画气泡）
                        if output_item.get("status") == "completed" and output_item.get(
                            "tool_name"
                        ) in ("generate_image", "show_last_image"):
                            image_name = companion_images.image_name_from_result(output_item.get("content"))
                            if image_name and image_name not in shown:
                                try:
                                    await _push_image(context, tts_manager, websocket_send, image_name)
                                    shown.add(image_name)
                                except Exception as _e:
                                    logger.warning(f"图片放进对话失败: {_e}")

                        # A model response alone cannot start capture. Dispatch only the
                        # matching local tool's request; the current client reports when capture actually starts.
                        if _status == "completed" and output_item.get("tool_name") in companion_tools.WATCH:
                            signal = companion_tools.take_watch_signal(context.mcp_client, output_item["tool_name"])
                            if signal is not None:
                                if not signal:
                                    clear_watch_context(client_uid)
                                    jikimao_watch_memory.stop_watching(client_uid)
                                await websocket_send(json.dumps({"type": "jikimao-screen", "on": signal}))

                    elif isinstance(output_item, (SentenceOutput, AudioOutput)):
                        spoke_since_tool = True
                        if isinstance(turn_state, dict):
                            turn_state["has_spoken"] = True
                        if not pair and not backfill_scheduled and not skip_history and metadata.get("user_audio_b64"):
                            backfill_scheduled = True
                            jikimao_audio_input.schedule_transcript_backfill(
                                wav_b64=metadata["user_audio_b64"],
                                old_mem_text=metadata.get("_stored_mem_text")
                                or (turn_state.get("mem_text") if isinstance(turn_state, dict) else stored_history_text),
                                old_history_text=stored_history_text,
                                is_stranger=is_stranger,
                                agent_engine=context.agent_engine,
                                conf_uid=history_role,
                                history_uid=history_uid if message_id else None,
                                message_id=message_id,
                            )
                        # Handle SentenceOutput or AudioOutput
                        response_part = await process_agent_output(
                            output=output_item,
                            character_config=context.character_config,
                            live2d_model=context.live2d_model,
                            tts_engine=context.tts_engine,
                            websocket_send=websocket_send,  # Pass websocket_send for audio/tts messages
                            tts_manager=tts_manager,
                            translate_engine=context.translate_engine if not pair and current_language() == "default" else None,
                        )
                        # Ensure response_part is treated as a string before concatenation
                        response_part_str = (
                            str(response_part) if response_part is not None else ""
                        )
                        if pair and companion_tools.local_choice_labels(getattr(context, "mcp_client", None)):
                            response_part_str = _caption(pair)
                        full_response = append_caption(full_response, response_part_str, current_language())
                    else:
                        logger.warning(
                            f"Received unexpected item type from agent chat stream: {type(output_item)}"
                        )
                        logger.debug(f"Unexpected item content: {output_item}")

        except Exception as e:
            logger.exception(
                f"Error processing agent response stream: {e}"
            )  # Log with stack trace
            await websocket_send(
                json.dumps(
                    {
                        "type": "error",
                        "message": f"Error processing agent response: {str(e)}",
                    }
                )
            )
            # full_response will contain partial response before error
        # --- End processing agent response ---

        await finalize_conversation_turn(
            tts_manager=tts_manager,
            websocket_send=websocket_send,
            client_uid=client_uid,
        )

        watch_comment = metadata.get("proactive_speak") and (
            metadata.get("watch_hook") or metadata.get("watching_screen")
        )
        if (full_response and not is_stranger and not metadata.get("idle_peek")
                and (remember_dialogue or watch_comment)
                and watch_turn == jikimao_watch_memory.segment_token(client_uid)):
            jikimao_watch_memory.note_dialogue(client_uid, "assistant", full_response)
        if (history_uid and full_response and not skip_history
                and history_uid == context.history_uid and history_role == context.character_config.conf_uid):
            await asyncio.to_thread(
                store_message,
                conf_uid=history_role,
                history_uid=history_uid,
                role="ai",
                content=full_response,
                name=context.character_config.character_name,
                avatar=context.character_config.avatar, watch_clip=clip_turn,
            )
            logger.debug("Assistant reply stored")
            if remember_dialogue and not clip_turn and message_id is not None:
                from ..jikimao_memory import start_daily_summary
                start_daily_summary(after_turn=True)

        if not metadata.get("proactive_speak"):
            jikimao_watch_memory.note_conversation_activity(client_uid)
        jikimao_idle_peek.note_activity(client_uid)
        return full_response  # Return accumulated full_response

    except asyncio.CancelledError:
        logger.info(f"🤡👍 Conversation {session_emoji} cancelled because interrupted.")
        raise
    except Exception as e:
        logger.error(f"Error in conversation chain: {e}")
        await websocket_send(
            json.dumps({"type": "error", "message": f"Conversation error: {str(e)}"})
        )
        try:
            await websocket_send(
                json.dumps({"type": "control", "text": "conversation-chain-end"})
            )
        except Exception:
            pass
        raise
    finally:
        cleanup_conversation(tts_manager, session_emoji)
