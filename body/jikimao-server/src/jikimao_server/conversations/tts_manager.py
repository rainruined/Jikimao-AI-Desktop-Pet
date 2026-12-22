"""Pipeline synthesis in parallel, but send each caption and its audio in order."""
import asyncio
from contextlib import contextmanager
import json

from loguru import logger

from ..jikimao_tts_prefetch import SpeechTurn, audible, first_expression
from ..utils.stream_audio import prepare_audio_payload


class TTSTaskManager:
    def __init__(self):
        self.task_list: list[asyncio.Task] = []
        self._turn = None

    @property
    def turn_voice(self):
        """Return the same snapshot that will synthesize this turn."""
        return self._turn.engine if self._turn is not None else None

    @contextmanager
    def turn(self, engine, *, translate=False, request_text=None):
        """Hold one voice for the entire response, including its prefetch requests."""
        if self.task_list:
            raise RuntimeError("Drain previous speech before changing turns")
        from ..tts.delivery import quiet_request
        self._turn = SpeechTurn(engine, prefetch=not translate, quiet=quiet_request(request_text))
        with self._turn.bind():
            try:
                yield self
            finally:
                self.clear()

    async def speak(self, tts_text, display_text, actions, live2d_model, tts_engine, websocket_send):
        if self._turn is None:
            self._turn = SpeechTurn(tts_engine)
        previous = self.task_list[-1] if self.task_list else None
        task = asyncio.create_task(self._deliver(
            self._turn, previous, tts_text, display_text, actions, websocket_send
        ))
        self.task_list.append(task)

    @staticmethod
    def _pack(turn, path, display, actions, spoken_text=None):
        try:
            return prepare_audio_payload(audio_path=path, display_text=display, actions=actions,
                                         spoken_text=spoken_text)
        finally:
            if path:
                turn.engine.remove_file(path)

    async def _deliver(self, turn, previous, text, display, actions, send):
        path = None
        try:
            if audible(text):
                try:
                    path = await turn.synthesize(text, first_expression(actions))
                except Exception as exc:
                    logger.warning("Speech unavailable ({}), showing subtitles", type(exc).__name__)
            # Synthesis can finish out of order. Echo tracking and WebSocket writes cannot.
            if previous:
                await previous
            if turn.closed:
                return
            if path:
                owned, path = path, None
                try:
                    payload = await asyncio.to_thread(self._pack, turn, owned, display, actions, text)
                except Exception as exc:
                    logger.warning("Audio packaging failed ({})", type(exc).__name__)
                    payload = self._pack(turn, None, display, actions)
            else:
                payload = self._pack(turn, None, display, actions)
            if not turn.closed:
                await send(json.dumps(payload))
                if payload.get("audio"):
                    from ..performance import audio_sent
                    audio_sent()
        finally:
            if path:
                turn.engine.remove_file(path)

    async def drain(self):
        """Wait through the final WebSocket write, including silent caption payloads."""
        if self.task_list:
            await asyncio.gather(*self.task_list)
            self.task_list.clear()

    def clear(self):
        if self._turn:
            self._turn.clear()
            self._turn = None
        for task in self.task_list:
            if not task.done():
                task.cancel()
            elif not task.cancelled():
                task.exception()
        self.task_list.clear()
