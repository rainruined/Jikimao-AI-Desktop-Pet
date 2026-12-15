from typing import Dict, List, Optional, Callable, TypedDict
from fastapi import WebSocket, WebSocketDisconnect
import asyncio
import json
from enum import Enum
import numpy as np
from loguru import logger

from .service_context import ServiceContext
from .asr.availability import UnavailableASR, unavailable_fields
from .chat_group import (
    ChatGroupManager,
    handle_group_operation,
    handle_client_disconnect,
    broadcast_to_group,
)
from .message_handler import message_handler
from .utils.stream_audio import prepare_audio_payload
from .chat_history_manager import (
    create_new_history,
    resume_history,
    get_history,
    delete_history,
    get_history_list,
)
from .config_manager.utils import scan_config_alts_directory, scan_bg_directory
from . import jikimao_tap, voice_enrollment
from .memory_scope import bind_role
from .music_dance import DanceSignals
from . import initiative, jikimao_watch_memory, watch_archive
from .conversation_recall import background_window
from . import jikimao_idle_peek
from . import jikimao_reminders
from .conversations.watch_command import accept_watch_state, clear_watch_context, watch_context
from .conversations.conversation_handler import (
    clear_input_state,
    note_manual_watch_change,
    owner_asr_pending,
    handle_conversation_trigger,
    handle_group_interrupt,
    handle_individual_interrupt,
)


class MessageType(Enum):
    """Enum for WebSocket message types"""

    GROUP = ["add-client-to-group", "remove-client-from-group"]
    HISTORY = [
        "fetch-history-list",
        "fetch-and-set-history",
        "create-new-history",
        "delete-history",
    ]
    CONVERSATION = ["mic-audio-end", "text-input", "ai-speak-signal"]
    CONFIG = ["fetch-configs", "switch-config"]
    CONTROL = ["interrupt-signal", "audio-play-start"]
    DATA = ["mic-audio-data"]


class WSMessage(TypedDict, total=False):
    """Type definition for WebSocket messages"""

    type: str
    action: Optional[str]
    text: Optional[str]
    audio: Optional[List[float]]
    images: Optional[List[str]]
    history_uid: Optional[str]
    file: Optional[str]
    display_text: Optional[dict]
    token: Optional[str]


class WebSocketHandler:
    """Handles WebSocket connections and message routing"""

    def __init__(self, default_context_cache: ServiceContext):
        """Initialize the WebSocket handler with default context"""
        self.client_connections: Dict[str, WebSocket] = {}
        self.client_contexts: Dict[str, ServiceContext] = {}
        self.chat_group_manager = ChatGroupManager()
        self.current_conversation_tasks: Dict[str, Optional[asyncio.Task]] = {}
        self.default_context_cache = default_context_cache
        self.received_data_buffers: Dict[str, np.ndarray] = {}
        self.music_dance = DanceSignals()

        # Message handlers mapping
        self._message_handlers = self._init_message_handlers()

    def _init_message_handlers(self) -> Dict[str, Callable]:
        """Initialize message type to handler mapping"""
        return {
            "add-client-to-group": self._handle_group_operation,
            "remove-client-from-group": self._handle_group_operation,
            "request-group-info": self._handle_group_info,
            "fetch-history-list": self._handle_history_list_request,
            "fetch-and-set-history": self._handle_fetch_history,
            "create-new-history": self._handle_create_history,
            "delete-history": self._handle_delete_history,
            "interrupt-signal": self._handle_interrupt,
            "mic-barge-in": self._handle_barge_in,
            "mic-audio-data": self._handle_audio_data,
            "mic-audio-end": self._handle_conversation_trigger,
            "raw-audio-data": self._handle_raw_audio_data,
            "text-input": self._handle_conversation_trigger,
            "ai-speak-signal": self._handle_conversation_trigger,
            "fetch-configs": self._handle_fetch_configs,
            "switch-config": self._handle_config_switch,
            "fetch-backgrounds": self._handle_fetch_backgrounds,
            "audio-play-start": self._handle_audio_play_start,
            "request-init-config": self._handle_init_config_request,
            "heartbeat": self._handle_heartbeat,
            "jikimao-tap": self._handle_jikimao_tap,
            "music-dance-toggle": self._handle_music_dance_toggle,
            "jikimao-watch-frame": self._handle_jikimao_watch_frame,
            "jikimao-watch-state": self._handle_jikimao_watch_state,
            "jikimao-idle-peek-frame": self._handle_jikimao_idle_peek_frame,
            "jikimao-peek-toggle": self._handle_jikimao_peek_toggle,
        }

    async def handle_new_connection(
        self, websocket: WebSocket, client_uid: str
    ) -> None:
        """
        Handle new WebSocket connection setup

        Args:
            websocket: The WebSocket connection
            client_uid: Unique identifier for the client

        Raises:
            Exception: If initialization fails
        """
        try:
            session_service_context = await self._init_service_context(
                websocket.send_text, client_uid
            )

            await self._store_client_data(
                websocket, client_uid, session_service_context
            )

            await self._send_initial_messages(
                websocket, client_uid, session_service_context
            )

            if not isinstance(session_service_context.asr_engine, UnavailableASR):
                from . import jikimao_voiceprint
                await websocket.send_text(json.dumps({
                    "type": "jikimao-mic-status",
                    "decision": "ready" if jikimao_voiceprint.PRINT.is_file() else "off",
                }))

            # 极其猫补丁：连续记忆模式 —— 连接时自动接续该角色最近一条历史（只加载最近 24 条），不再每次像空白新会话
            try:
                conf_uid = session_service_context.character_config.conf_uid
                if conf_uid and not session_service_context.history_uid:
                    with bind_role(conf_uid):
                        uid = await asyncio.to_thread(resume_history, conf_uid)
                        session_service_context.history_uid = uid
                        await asyncio.to_thread(session_service_context.agent_engine.set_memory_from_history, conf_uid, uid)
            except Exception as e:
                logger.warning(f"自动加载连续对话记忆失败（不影响使用）: {e}")

            # 极其猫补丁：后台备好摸头台词（备用台词的语音 + 大脑写的滚动队列）
            with bind_role(session_service_context.character_config.conf_uid):
                jikimao_tap.schedule_warm_up(session_service_context)
                self._start_role_timers(client_uid)
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "jikimao-peek-state",
                        "on": jikimao_idle_peek.is_enabled(client_uid),
                        "windowOnly": True,
                    }
                )
            )

            logger.info(f"Connection established for client {client_uid}")

        except Exception as e:
            logger.error(
                f"Failed to initialize connection for client {client_uid}: {e}"
            )
            await self._cleanup_failed_connection(client_uid)
            raise

    def _start_role_timers(self, client_uid: str) -> None:
        # 极其猫补丁：定时提醒轮询器（到点自动开口叫主人）
        jikimao_reminders.start_client(
            client_uid=client_uid,
            speak_reminder_cb=self._speak_reminder,
            is_busy_cb=self._is_client_busy,
        )

        # 极其猫补丁：平时偶尔偷看屏幕（15~25 分钟随机，全程内存不落盘，可随时在右上角一键关掉）
        jikimao_idle_peek.start_client(
            client_uid=client_uid,
            request_peek_cb=self._request_idle_peek,
            speak_cb=self._speak_idle_peek,
            is_busy_cb=self._is_client_busy,
        )

    async def _store_client_data(
        self,
        websocket: WebSocket,
        client_uid: str,
        session_service_context: ServiceContext,
    ):
        """Store client data and initialize group status"""
        self.client_connections[client_uid] = websocket
        self.client_contexts[client_uid] = session_service_context
        self.received_data_buffers[client_uid] = np.array([])

        self.chat_group_manager.client_group_map[client_uid] = ""
        await self.send_group_update(websocket, client_uid)

    async def _send_initial_messages(
        self,
        websocket: WebSocket,
        client_uid: str,
        session_service_context: ServiceContext,
    ):
        """Send initial connection messages to the client"""
        await websocket.send_text(
            json.dumps({"type": "full-text", "text": "Connection established"})
        )

        await websocket.send_text(
            json.dumps(
                {
                    "type": "set-model-and-conf",
                    "model_info": session_service_context.live2d_model.model_info,
                    "conf_name": session_service_context.character_config.conf_name,
                    "conf_uid": session_service_context.character_config.conf_uid,
                    **unavailable_fields(session_service_context),
                    "client_uid": client_uid,
                }
            )
        )

        # Send initial group status
        await self.send_group_update(websocket, client_uid)

        engine = session_service_context.asr_engine
        if isinstance(engine, UnavailableASR):
            await self._notify_asr_unavailable(websocket, engine)
        else:
            await websocket.send_text(json.dumps({"type": "control", "text": "start-mic"}))

    @staticmethod
    async def _notify_asr_unavailable(websocket, engine):
        await websocket.send_text(json.dumps({
            "type": "jikimao-mic-status", "decision": "unavailable", "reason": engine.reason,
        }))

    async def _init_service_context(
        self, send_text: Callable, client_uid: str
    ) -> ServiceContext:
        """Initialize service context for a new session by cloning the default context"""
        session_service_context = ServiceContext()
        await session_service_context.load_cache(
            config=self.default_context_cache.config.model_copy(deep=True),
            system_config=self.default_context_cache.system_config.model_copy(
                deep=True
            ),
            character_config=self.default_context_cache.character_config.model_copy(
                deep=True
            ),
            live2d_model=self.default_context_cache.live2d_model,
            asr_engine=self.default_context_cache.asr_engine,
            tts_engine=self.default_context_cache.tts_engine,
            vad_engine=self.default_context_cache.vad_engine,
            agent_engine=self.default_context_cache.agent_engine,
            translate_engine=self.default_context_cache.translate_engine,
            mcp_server_registery=self.default_context_cache.mcp_server_registery,
            tool_adapter=self.default_context_cache.tool_adapter,
            send_text=send_text,
            client_uid=client_uid,
        )
        return session_service_context

    async def handle_websocket_communication(
        self, websocket: WebSocket, client_uid: str
    ) -> None:
        """
        Handle ongoing WebSocket communication

        Args:
            websocket: The WebSocket connection
            client_uid: Unique identifier for the client
        """
        try:
            while True:
                try:
                    data = await websocket.receive_json()
                    message_handler.handle_message(client_uid, data)
                    await self._route_message(websocket, client_uid, data)
                except WebSocketDisconnect:
                    raise
                except json.JSONDecodeError:
                    logger.error("Invalid JSON received")
                    continue
                except Exception as e:
                    logger.error(f"Error processing message: {e}")
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": str(e)})
                    )
                    continue

        except WebSocketDisconnect:
            logger.info(f"Client {client_uid} disconnected")
            raise
        except Exception as e:
            logger.error(f"Fatal error in WebSocket communication: {e}")
            raise

    async def _route_message(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """
        Route incoming message to appropriate handler

        Args:
            websocket: The WebSocket connection
            client_uid: Client identifier
            data: Message data
        """
        msg_type = data.get("type")
        if not msg_type:
            logger.warning("Message received without type")
            return

        if msg_type in ("mic-audio-data", "raw-audio-data", "mic-barge-in", "mic-audio-end") and isinstance(
                self.client_contexts[client_uid].asr_engine, UnavailableASR):
            # Drop before buffering, enrollment, speaker checks or native audio forwarding.
            return
        handler = self._message_handlers.get(msg_type)
        if handler:
            with bind_role(self.client_contexts[client_uid].character_config.conf_uid):
                await handler(websocket, client_uid, data)
        else:
            # 极其猫补丁：set-model-and-conf 是服务端发给前端的消息，测试脚本会原样回显，忽略即可
            if msg_type in ("frontend-playback-complete", "set-model-and-conf"):
                logger.debug(f"Ignored client message: {msg_type}")
            else:
                logger.warning(f"Unknown message type: {msg_type}")

    async def _handle_group_operation(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """Handle group-related operations"""
        operation = data.get("type")
        target_uid = data.get(
            "invitee_uid" if operation == "add-client-to-group" else "target_uid"
        )

        await handle_group_operation(
            operation=operation,
            client_uid=client_uid,
            target_uid=target_uid,
            chat_group_manager=self.chat_group_manager,
            client_connections=self.client_connections,
            send_group_update=self.send_group_update,
        )

    async def handle_disconnect(self, client_uid: str) -> None:
        """Handle client disconnection"""
        # Release uncommitted samples before any group/network cleanup can block.
        voice_enrollment.enrollment.disconnect(client_uid)
        self.received_data_buffers.pop(client_uid, None)
        self.music_dance.remove(client_uid)
        group = self.chat_group_manager.get_client_group(client_uid)
        if group:
            await handle_group_interrupt(
                group_id=group.group_id,
                heard_response="",
                current_conversation_tasks=self.current_conversation_tasks,
                chat_group_manager=self.chat_group_manager,
                client_contexts=self.client_contexts,
                broadcast_to_group=self.broadcast_to_group,
            )

        await handle_client_disconnect(
            client_uid=client_uid,
            chat_group_manager=self.chat_group_manager,
            client_connections=self.client_connections,
            send_group_update=self.send_group_update,
        )

        # Clean up other client data
        self.client_connections.pop(client_uid, None)
        self.client_contexts.pop(client_uid, None)
        if client_uid in self.current_conversation_tasks:
            task = self.current_conversation_tasks[client_uid]
            if task and not task.done():
                task.cancel()
            self.current_conversation_tasks.pop(client_uid, None)

        # Call context close to clean up resources (e.g., MCPClient)
        context = self.client_contexts.get(client_uid)
        if context:
            await context.close()

        logger.info(f"Client {client_uid} disconnected")
        clear_input_state(client_uid)
        clear_watch_context(client_uid)
        jikimao_watch_memory.cleanup_client(client_uid)
        jikimao_idle_peek.cleanup_client(client_uid)
        jikimao_reminders.cleanup_client(client_uid)
        message_handler.cleanup_client(client_uid)

    async def _cleanup_failed_connection(self, client_uid: str) -> None:
        """Clean up failed connection data"""
        voice_enrollment.enrollment.disconnect(client_uid)
        self.music_dance.remove(client_uid)
        self.client_connections.pop(client_uid, None)
        self.client_contexts.pop(client_uid, None)
        self.received_data_buffers.pop(client_uid, None)
        self.chat_group_manager.client_group_map.pop(client_uid, None)

        if client_uid in self.current_conversation_tasks:
            task = self.current_conversation_tasks[client_uid]
            if task and not task.done():
                task.cancel()
            self.current_conversation_tasks.pop(client_uid, None)

        clear_input_state(client_uid)
        clear_watch_context(client_uid)
        jikimao_watch_memory.cleanup_client(client_uid)
        jikimao_idle_peek.cleanup_client(client_uid)
        jikimao_reminders.cleanup_client(client_uid)
        message_handler.cleanup_client(client_uid)

    async def broadcast_to_group(
        self, group_members: list[str], message: dict, exclude_uid: str = None
    ) -> None:
        """Broadcasts a message to group members"""
        await broadcast_to_group(
            group_members=group_members,
            message=message,
            client_connections=self.client_connections,
            exclude_uid=exclude_uid,
        )

    async def send_group_update(self, websocket: WebSocket, client_uid: str):
        """Sends group information to a client"""
        group = self.chat_group_manager.get_client_group(client_uid)
        if group:
            current_members = self.chat_group_manager.get_group_members(client_uid)
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "group-update",
                        "members": current_members,
                        "is_owner": group.owner_uid == client_uid,
                    }
                )
            )
        else:
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "group-update",
                        "members": [],
                        "is_owner": False,
                    }
                )
            )

    async def _handle_interrupt(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle conversation interruption"""
        heard_response = data.get("text", "")
        context = self.client_contexts[client_uid]
        group = self.chat_group_manager.get_client_group(client_uid)

        if group and len(group.members) > 1:
            await handle_group_interrupt(
                group_id=group.group_id,
                heard_response=heard_response,
                current_conversation_tasks=self.current_conversation_tasks,
                chat_group_manager=self.chat_group_manager,
                client_contexts=self.client_contexts,
                broadcast_to_group=self.broadcast_to_group,
            )
        else:
            await handle_individual_interrupt(
                client_uid=client_uid,
                current_conversation_tasks=self.current_conversation_tasks,
                context=context,
                heard_response=heard_response,
            )

    async def _handle_history_list_request(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle request for chat history list"""
        context = self.client_contexts[client_uid]
        histories = await asyncio.to_thread(get_history_list, context.character_config.conf_uid)
        await websocket.send_text(
            json.dumps({"type": "history-list", "histories": histories})
        )

    async def _handle_fetch_history(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        """Handle fetching and setting specific chat history"""
        history_uid = data.get("history_uid")
        if not history_uid:
            return

        context = self.client_contexts[client_uid]
        # Update history_uid in service context
        context.history_uid = history_uid
        context.agent_engine.set_memory_from_history(
            conf_uid=context.character_config.conf_uid,
            history_uid=history_uid,
        )

        rows = await asyncio.to_thread(get_history, context.character_config.conf_uid, history_uid)
        messages = [msg for msg in rows if msg["role"] != "system"]
        await websocket.send_text(
            json.dumps({"type": "history-data", "messages": messages})
        )

    async def _handle_create_history(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle creation of new chat history"""
        context = self.client_contexts[client_uid]
        history_uid = create_new_history(context.character_config.conf_uid)
        if history_uid:
            context.history_uid = history_uid
            context.agent_engine.set_memory_from_history(
                conf_uid=context.character_config.conf_uid,
                history_uid=history_uid,
            )
            await websocket.send_text(
                json.dumps(
                    {
                        "type": "new-history-created",
                        "history_uid": history_uid,
                    }
                )
            )

    async def _handle_delete_history(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        """Handle deletion of chat history"""
        history_uid = data.get("history_uid")
        if not history_uid:
            return

        context = self.client_contexts[client_uid]
        role = context.character_config.conf_uid
        success = await asyncio.to_thread(delete_history, role, history_uid)
        if success:
            affected = [(cid, session) for cid, session in self.client_contexts.items()
                        if session.character_config.conf_uid == role and session.history_uid == history_uid]
            # Every window of the deleted conversation moves together to a clean
            # session. Keep other conversations and characters untouched.
            if affected:
                new_uid = await asyncio.to_thread(create_new_history, role)
                for cid, session in affected:
                    if session.history_uid != history_uid or session.character_config.conf_uid != role:
                        continue
                    task = self.current_conversation_tasks.get(cid)
                    if task and not task.done() and task is not asyncio.current_task():
                        task.cancel()
                    session.history_uid = new_uid
                    session.agent_engine.set_memory_from_history(role, "")
                    client = getattr(session, "mcp_client", None)
                    if getattr(client, "_companion", None) is not None:
                        client._companion = None
        await websocket.send_text(
            json.dumps(
                {
                    "type": "history-deleted",
                    "success": success,
                    "history_uid": history_uid,
                }
            )
        )

    async def _handle_barge_in(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        # Keep this clip out of received_data_buffers, history, enrollment and ASR.
        # The renderer owns cancellation because the user may have muted or
        # switched roles while this short speaker check was running.
        from .mic_filter import confirm_barge_in
        request = data.get("id")
        if type(request) is not int or not 0 < request <= 2 ** 53 - 1:
            return
        watching = jikimao_watch_memory.is_watching(client_uid)
        confirmed = False
        if data.get("watching") is watching:
            confirmed = await confirm_barge_in(
                data.get("audio"), watching=watching, margin=data.get("voiceMargin", 0))
        await websocket.send_text(json.dumps({
            "type": "mic-barge-in-result", "id": request, "confirmed": confirmed,
        }))

    async def _handle_audio_data(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle incoming audio data"""
        audio_data = data.get("audio", [])
        if audio_data:
            self.received_data_buffers[client_uid] = np.append(
                self.received_data_buffers[client_uid],
                np.array(audio_data, dtype=np.float32),
            )

    async def _handle_raw_audio_data(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle incoming raw audio data for VAD processing"""
        context = self.client_contexts[client_uid]
        chunk = data.get("audio", [])
        if chunk:
            for audio_bytes in context.vad_engine.detect_speech(chunk):
                if audio_bytes == b"<|PAUSE|>":
                    await websocket.send_text(
                        json.dumps({"type": "control", "text": "interrupt"})
                    )
                elif audio_bytes == b"<|RESUME|>":
                    pass
                elif len(audio_bytes) > 1024:
                    # Detected audio activity (voice)
                    self.received_data_buffers[client_uid] = np.append(
                        self.received_data_buffers[client_uid],
                        np.frombuffer(audio_bytes, dtype=np.int16).astype(np.float32),
                    )
                    await websocket.send_text(
                        json.dumps({"type": "control", "text": "mic-audio-end"})
                    )

    async def _handle_conversation_trigger(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle triggers that start a conversation"""
        automatic = data.get("type") == "ai-speak-signal"
        if automatic:
            if data.get("declined") is True:
                jikimao_watch_memory.decline_comment(client_uid, data.get("token"))
                return
            version = initiative.version()
            # Screen sharing is between the owner and this pet only.
            if len(self.chat_group_manager.get_group_members(client_uid)) > 1:
                return
            if not jikimao_watch_memory.consume_comment(client_uid, data.get("token")):
                return
            turn = jikimao_watch_memory.active_comment(client_uid, data.get("token"))
        elif data.get("type") == "text-input":
            jikimao_watch_memory.note_conversation_activity(client_uid)
            jikimao_idle_peek.note_activity(client_uid)
        elif (data.get("type") == "mic-audio-end" and "voiceEnrollment" not in data
              and len(self.received_data_buffers.get(client_uid, ()))
              and not jikimao_watch_memory.is_watching(client_uid)):
            from .mic_filter import music_in_background
            # An in-flight dance hint can only tighten the local speech gate.
            # A missing hint must never turn off the independent output check.
            active = data.get("musicPlaying") is True or await music_in_background()
            if client_uid not in self.client_contexts:
                return
            data = {**data, "musicPlaying": active}
        try:
            task = await handle_conversation_trigger(
                msg_type=data.get("type", ""),
                data=data,
                client_uid=client_uid,
                context=self.client_contexts[client_uid],
                websocket=websocket,
                client_contexts=self.client_contexts,
                client_connections=self.client_connections,
                chat_group_manager=self.chat_group_manager,
                received_data_buffers=self.received_data_buffers,
                current_conversation_tasks=self.current_conversation_tasks,
                broadcast_to_group=self.broadcast_to_group,
            )
        except BaseException:
            if automatic:
                jikimao_watch_memory.finish_comment(client_uid, turn)
            raise
        if automatic and isinstance(task, asyncio.Task):
            def done(finished):
                try:
                    result = finished.result()
                except (asyncio.CancelledError, Exception):
                    result = ""
                jikimao_watch_memory.finish_comment(client_uid, turn, result)

            task.add_done_callback(done)
            if self.current_conversation_tasks.get(client_uid) is task:
                self._track_automatic(client_uid, "watch", version)
            else:
                task.cancel()
        elif automatic:
            jikimao_watch_memory.finish_comment(client_uid, turn)

    def _track_automatic(self, uid, kind, version):
        """Revoking one feature must never cancel a subsequent manual turn."""
        task = self.current_conversation_tasks.get(uid)
        if not task or task.done():
            return

        async def reset_ui():
            ws = self.client_connections.get(uid)
            if ws and self.current_conversation_tasks.get(uid) is task:
                try:
                    await ws.send_text(json.dumps({"type": "interrupt-signal"}))
                except Exception:
                    pass  # Already disconnected.

        def finished(done):
            if done.cancelled():
                asyncio.create_task(reset_ui())

        task.add_done_callback(finished)
        initiative.track(task, uid, kind, version)
        if kind == "watch" and not jikimao_watch_memory.is_shared(uid):
            task.cancel()

    async def _handle_fetch_configs(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle fetching available configurations"""
        context = self.client_contexts[client_uid]
        config_files = scan_config_alts_directory(context.system_config.config_alts_dir)
        await websocket.send_text(
            json.dumps({"type": "config-files", "configs": config_files, **unavailable_fields(context)})
        )

    async def _handle_config_switch(
        self, websocket: WebSocket, client_uid: str, data: dict
    ):
        """Handle switching to a different configuration"""
        config_file_name = data.get("file")
        if config_file_name:
            context = self.client_contexts[client_uid]
            if self._is_client_busy(client_uid):
                await websocket.send_text(json.dumps({"type": "error", "message": "请等本轮对话结束再切换角色"}))
                return
            old_role = context.character_config.conf_uid
            was_available = not isinstance(context.asr_engine, UnavailableASR)
            await context.handle_config_switch(websocket, config_file_name)
            if was_available and isinstance(context.asr_engine, UnavailableASR):
                self.received_data_buffers[client_uid] = np.array([])
                await self._notify_asr_unavailable(websocket, context.asr_engine)
            new_role = context.character_config.conf_uid
            if old_role != new_role:
                clear_input_state(client_uid)
                clear_watch_context(client_uid)
                jikimao_watch_memory.cleanup_client(client_uid)
                jikimao_idle_peek.cleanup_client(client_uid)
                jikimao_reminders.cleanup_client(client_uid)
                # A role switch can reuse this socket. Stop the actual track,
                # including any outstanding source grant from the old role.
                await websocket.send_text(json.dumps({"type": "jikimao-screen", "on": False}))
                await websocket.send_text(json.dumps({"type": "jikimao-peek-state", "on": False, "windowOnly": True}))
                with bind_role(new_role):
                    self._start_role_timers(client_uid)
                    from .jikimao_memory import start_daily_summary
                    uid = await asyncio.to_thread(resume_history, new_role)
                    context.history_uid = uid
                    await asyncio.to_thread(context.agent_engine.set_memory_from_history, new_role, uid)
                    jikimao_tap.schedule_warm_up(context)
                    start_daily_summary()

    async def _handle_fetch_backgrounds(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle fetching available background images"""
        bg_files = scan_bg_directory()
        await websocket.send_text(
            json.dumps({"type": "background-files", "files": bg_files})
        )

    async def _handle_audio_play_start(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """
        Handle audio playback start notification
        """
        group_members = self.chat_group_manager.get_group_members(client_uid)
        if len(group_members) > 1:
            display_text = data.get("display_text")
            if display_text:
                silent_payload = prepare_audio_payload(
                    audio_path=None,
                    display_text=display_text,
                    actions=None,
                    forwarded=True,
                )
                await self.broadcast_to_group(
                    group_members, silent_payload, exclude_uid=client_uid
                )

    def _is_client_busy(self, client_uid: str) -> bool:
        task = self.current_conversation_tasks.get(client_uid)
        return bool(task and not task.done()) or owner_asr_pending(client_uid)

    def _get_watch_context_hint(self, client_uid: str) -> str:
        """提取最近几轮对话里提到的作品/角色线索，帮后台观察器认准人名。"""
        context = self.client_contexts.get(client_uid)
        if not context:
            return ""
        title, _ = jikimao_watch_memory.current_work(client_uid)
        aliases = watch_archive._season_keys(watch_archive.title_key(title)) if title else ()
        picked = []
        for m in background_window(context.agent_engine, 5):
            # A previous assistant guess or a joke about another show is not cast evidence.
            if m["role"] != "user":
                continue
            c = m["content"].strip()
            if c == "[Interrupted by user]" or c.startswith(jikimao_tap.ACTION_PREFIXES):
                continue
            named = watch_archive._named_key(c)
            if watch_archive._several_titles(c) or (aliases and named is not None and named not in aliases):
                continue
            c = c.replace("[User has also provided images]", "").replace("\n", " ").strip()
            if c:
                picked.append(f"主人: {c[:90]}")
        return "\n".join(picked)[:400]

    async def _request_watch_comment(
        self, client_uid: str, fallback_frame: Optional[str]
    ) -> None:
        """由看番观察器触发主动插嘴：先让前端立刻抓最新帧，兜底直接用缓存帧发起。"""
        ws = self.client_connections.get(client_uid)
        context = self.client_contexts.get(client_uid)
        if not ws or not context or self._is_client_busy(client_uid):
            return
        token = jikimao_watch_memory.pending_token(client_uid)
        if not token or len(self.chat_group_manager.get_group_members(client_uid)) > 1:
            return
        try:
            await ws.send_text(json.dumps({"type": "jikimao-request-watch-comment", "token": token}))
        except Exception as e:
            logger.warning(f"通知前端抓帧主动插嘴失败: {e}")
            return

        # 兜底：如果前端未在 2.5 秒内回传 ai-speak-signal（例如旧版前端），后端直接用缓存帧触发
        async def _fallback():
            await asyncio.sleep(2.5)
            if (
                client_uid not in self.client_connections
                or jikimao_watch_memory.pending_token(client_uid) != token
                or self._is_client_busy(client_uid)
                or not jikimao_watch_memory.is_watching(client_uid)
            ):
                return
            if not fallback_frame:
                return
            await self._handle_conversation_trigger(
                ws,
                client_uid,
                {
                    "type": "ai-speak-signal",
                    "token": token,
                    "idle_time": 60,
                    "images": [
                        {
                            "source": "screen",
                            "data": fallback_frame,
                            "mime_type": "image/jpeg",
                        }
                    ],
                },
            )

        asyncio.create_task(_fallback())

    async def _handle_music_dance_toggle(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        await self.music_dance.toggle(client_uid, websocket.send_text, data.get("enabled") is True)

    async def _handle_jikimao_watch_state(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """极其猫补丁：前端屏幕共享开关状态同步给后端看番观察器。"""
        # Manual off must invalidate a delayed start even with watch memory
        # disabled, a stale frame lease, or a source picker still pending.
        previous = watch_context(client_uid)
        if not accept_watch_state(client_uid, data):
            # A late permission grant may still be live in the renderer after
            # the server's deadline. Cancel only that exact opening attempt.
            request = data.get("request_id")
            if websocket is not None and data.get("on") is True and isinstance(request, str) and request:
                await websocket.send_text(json.dumps({
                    "type": "jikimao-screen", "on": False, "cancel_request_id": request,
                }))
            return
        if data.get("request_id") is None and (
            data.get("on") is True or previous or data.get("manual") is True
        ):
            note_manual_watch_change(client_uid)
        jikimao_idle_peek.note_activity(client_uid)
        if data.get("on") is True:
            jikimao_watch_memory.start_watching(
                client_uid=client_uid,
                shared=True,
                request_comment_cb=self._request_watch_comment,
                is_busy_cb=self._is_client_busy,
                get_context_hint_cb=self._get_watch_context_hint,
            )
        else:
            jikimao_watch_memory.stop_watching(client_uid)

    async def _handle_jikimao_watch_frame(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """Frames alone cannot start sharing or reopen a stopped session."""
        if not jikimao_watch_memory.is_shared(client_uid):
            return
        image = data.get("image")
        if not isinstance(image, str) or not image.startswith("data:image"):
            return
        changed = bool(data.get("changed", True))
        jikimao_watch_memory.push_frame(
            client_uid=client_uid,
            image_data_url=image,
            visual_changed=changed,
            request_comment_cb=self._request_watch_comment,
            is_busy_cb=self._is_client_busy,
            get_context_hint_cb=self._get_watch_context_hint,
        )

    async def _speak_reminder(self, client_uid: str, prompt: str) -> None:
        ws = self.client_connections.get(client_uid)
        context = self.client_contexts.get(client_uid)
        if not ws or not context or self._is_client_busy(client_uid):
            return
        from .conversations.single_conversation import process_single_conversation
        from .conversations.conversation_utils import EMOJI_LIST

        self.current_conversation_tasks[client_uid] = asyncio.create_task(
            process_single_conversation(
                context=context,
                websocket_send=ws.send_text,
                client_uid=client_uid,
                user_input=prompt,
                images=None,
                session_emoji=np.random.choice(EMOJI_LIST),
                metadata={
                    "proactive_speak": True,
                    "skip_memory": True,
                    "skip_history": True,
                },
            )
        )

    async def _request_idle_peek(self, client_uid: str, token: str, hwnd: str) -> None:
        ws = self.client_connections.get(client_uid)
        if not ws or self._is_client_busy(client_uid):
            return
        await ws.send_text(json.dumps({"type": "jikimao-request-window-peek", "token": token, "hwnd": hwnd}))

    async def _speak_idle_peek(
        self, client_uid: str, prompt: str, image_data_url: str
    ) -> None:
        version = initiative.version()
        if not jikimao_idle_peek.is_enabled(client_uid) or initiative.mode() == "quiet":
            return
        ws = self.client_connections.get(client_uid)
        context = self.client_contexts.get(client_uid)
        if not ws or not context or self._is_client_busy(client_uid):
            return
        from .conversations.single_conversation import process_single_conversation
        from .conversations.conversation_utils import EMOJI_LIST

        self.current_conversation_tasks[client_uid] = asyncio.create_task(
            process_single_conversation(
                context=context,
                websocket_send=ws.send_text,
                client_uid=client_uid,
                user_input=prompt,
                images=[
                    {
                        "source": "upload",
                        "data": image_data_url,
                        "mime_type": "image/jpeg",
                    }
                ],
                session_emoji=np.random.choice(EMOJI_LIST),
                metadata={
                    "proactive_speak": True,
                    "idle_peek": True,
                    "skip_memory": True,
                    "skip_history": True,
                },
            )
        )
        self._track_automatic(client_uid, "peek", version)

    async def _handle_jikimao_idle_peek_frame(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """极其猫补丁：接收前端内存截帧用于平时偶尔偷看，处理完即丢弃，不写任何文件。"""
        image = data.get("image")
        if isinstance(image, str) and image.startswith("data:image"):
            asyncio.create_task(jikimao_idle_peek.handle_peek_frame(client_uid, image, data.get("token"), data.get("hwnd")))

    async def _handle_jikimao_peek_toggle(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """极其猫补丁：前端一键开关平时偶尔偷看屏幕。"""
        on = jikimao_idle_peek.set_enabled(client_uid, data.get("on") is True and data.get("windowOnly") is True)
        await websocket.send_text(json.dumps({"type": "jikimao-peek-state", "on": on, "windowOnly": True}))

    async def _handle_jikimao_tap(
        self, websocket: WebSocket, client_uid: str, data: dict
    ) -> None:
        """极其猫补丁：摸头/戳身体 → 马上播一句预先合成好的台词，不经过大脑，没有思考延迟"""
        jikimao_idle_peek.note_activity(client_uid)
        jikimao_watch_memory.note_conversation_activity(client_uid)
        task = self.current_conversation_tasks.get(client_uid)
        if task and not task.done():
            logger.debug("Tap ignored: a conversation is running")
            return
        # 当成一轮对话登记：打断能停掉它，也不会和别的回答叠在一起
        self.current_conversation_tasks[client_uid] = asyncio.create_task(
            jikimao_tap.react(
                self.client_contexts[client_uid],
                websocket.send_text,
                data.get("part"),
                data.get("count"),
            )
        )

    async def _handle_group_info(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle group info request"""
        await self.send_group_update(websocket, client_uid)

    async def _handle_init_config_request(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle request for initialization configuration"""
        context = self.client_contexts.get(client_uid)
        if not context:
            context = self.default_context_cache

        await websocket.send_text(
            json.dumps(
                {
                    "type": "set-model-and-conf",
                    "model_info": context.live2d_model.model_info,
                    "conf_name": context.character_config.conf_name,
                    "conf_uid": context.character_config.conf_uid,
                    **unavailable_fields(context),
                    "client_uid": client_uid,
                }
            )
        )

    async def _handle_heartbeat(
        self, websocket: WebSocket, client_uid: str, data: WSMessage
    ) -> None:
        """Handle heartbeat messages from clients"""
        try:
            await websocket.send_json({"type": "heartbeat-ack"})
        except Exception as e:
            logger.error(f"Error sending heartbeat acknowledgment: {e}")
