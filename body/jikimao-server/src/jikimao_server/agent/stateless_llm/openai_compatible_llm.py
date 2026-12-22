"""Description: This file contains the implementation of the `AsyncLLM` class.
This class is responsible for handling asynchronous interaction with OpenAI API compatible
endpoints for language generation.
"""

from contextlib import asynccontextmanager
from copy import copy
import json
from typing import AsyncIterator, List, Dict, Any
from openai import (
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    DefaultAsyncHttpxClient,
    APIError,
    APIConnectionError,
    RateLimitError,
    NotGiven,
    NOT_GIVEN,
)
import httpx
from openai.types.chat.chat_completion_chunk import ChoiceDeltaToolCall
from loguru import logger

from .stateless_llm_interface import StatelessLLMInterface
from ...mcpp.types import ToolCallObject
from ...backend_api import backend_api, foreground_auth
from ...local_endpoint import is_loopback, local_endpoint, local_key, local_model_id
from ...model_policy import (DEEPSEEK_ROOTS, DEFAULT_PROXY, GEMINI_API, GEMINI_LITE, XAI_API, foreground_models, gemini_options, launch_models,
                             direct_grok, normalize_endpoint, quick_enabled, watch_reply_models)
from ... import task_budget

import asyncio
import os

FIRST_CHUNK_TIMEOUT = float(os.environ.get("JIKIMAO_FIRST_CHUNK_TIMEOUT", "20"))
GROK_FIRST_CHUNK_TIMEOUT = float(os.environ.get("JIKIMAO_GROK_FIRST_CHUNK_TIMEOUT",
                                               os.environ.get("JIKIMAO_FIRST_CHUNK_TIMEOUT", "60")))
RETRY_FIRST_CHUNK_TIMEOUT = float(os.environ.get("JIKIMAO_RETRY_FIRST_CHUNK_TIMEOUT", "28"))


def _turn_has_image(messages: List[Dict[str, Any]]) -> bool:
    """这一轮（最后一条用户消息）里有没有图片。"""
    for m in reversed(messages):
        if m.get("role") == "user":
            content = m.get("content")
            return isinstance(content, list) and any(
                isinstance(p, dict) and p.get("type") == "image_url" for p in content
            )
    return False


def new_client(base_url, key, *, local_model=False, role_scoped=False, **kwargs):
    if local_model:
        base_url = local_endpoint(base_url)
        auth = foreground_auth(base_url, local_key(key or ""), environ={})
    else:
        auth = foreground_auth(base_url, key, environ={}) if role_scoped else foreground_auth(base_url, key)
    loopback = is_loopback(base_url)
    if role_scoped or os.getenv("JIKIMAO_PORTABLE") == "1" or normalize_endpoint(base_url) != "https://api.openai.com/v1":
        # The SDK would otherwise forward OpenAI account metadata to unrelated providers.
        from openai import Omit
        auth.setdefault("default_headers", {}).update({
            "OpenAI-Organization": Omit(), "OpenAI-Project": Omit(),
        })
        kwargs.update(organization="", project="", webhook_secret="")
    return AsyncOpenAI(
        base_url=base_url,
        **auth,
        http_client=DefaultAsyncHttpxClient(
            trust_env=not loopback,
            follow_redirects=False, limits=httpx.Limits(
                max_connections=24, max_keepalive_connections=8, keepalive_expiry=75,
            ),
        ),
        timeout=90.0 if local_model else 25.0, max_retries=0, **kwargs,
    )


def _local_messages(messages):
    """Accept text-only templates, retaining vision inputs on the same endpoint."""
    result = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            parts = [p for p in content if not isinstance(p, dict) or p.get("type") != "input_audio"]
            if all(isinstance(p, dict) and p.get("type") == "text" for p in parts):
                parts = "\n\n".join(p.get("text", "") for p in parts)
            message = {**message, "content": parts}
        result.append(message)
    return result


class _Lease:
    """One SDK instance may serve several sockets through their final tool results."""

    def __init__(self, client):
        self.client = client
        self.users = 0
        self.retired = False

    async def close_if_idle(self):
        if self.retired and not self.users and self.client is not None:
            client, self.client = self.client, None
            try:
                await client.close()
            except Exception as exc:
                logger.warning("关闭旧模型连接失败 ({})", type(exc).__name__)


def _valid_tools(pending, finish):
    if finish not in ("tool_calls", "stop", "function_call"):
        return False
    ids = set()
    for item in pending.values():
        function = item["function"]
        if not item["id"] or item["id"] in ids or not function["name"]:
            return False
        ids.add(item["id"])
        try:
            if not isinstance(json.loads(function["arguments"]), dict):
                return False
        except (TypeError, ValueError, RecursionError):
            return False
    return True


class AsyncLLM(StatelessLLMInterface):
    def __init__(
        self,
        model: str,
        base_url: str,
        llm_api_key: str = "",
        organization_id: str = "z",
        project_id: str = "z",
        temperature: float = 1.0,
        local_model: bool = False,
        role_scoped: bool = False,
        connection_blocked: str = "",
        grok_dual: bool = False,
        grok_voice: bool = False,
    ):
        """
        Initializes an instance of the `AsyncLLM` class.

        Parameters:
        - model (str): The model to be used for language generation.
        - base_url (str): The base URL for the OpenAI API.
        - organization_id (str, optional): The organization ID for the OpenAI API. Defaults to "z".
        - project_id (str, optional): The project ID for the OpenAI API. Defaults to "z".
        - llm_api_key (str, optional): The API key for the configured service.
        - temperature (float, optional): What sampling temperature to use, between 0 and 2. Defaults to 1.0.
        """
        self.local_model = local_model
        self.grok_dual = grok_dual
        self.grok_voice = grok_voice is True and not local_model and normalize_endpoint(base_url) == XAI_API
        self.connection_blocked = connection_blocked
        self.base_url = local_endpoint(base_url) if local_model else base_url
        self.model = local_model_id(model) if local_model else model
        self.temperature = temperature
        self.client = new_client(self.base_url, llm_api_key, local_model=local_model, role_scoped=role_scoped,
                                 organization=organization_id, project=project_id)
        self._lease = _Lease(self.client)
        self.support_tools = True

        logger.info("Initialized foreground model client")

    @asynccontextmanager
    async def pinned(self):
        # The snapshot is taken before context loading can yield to a settings change.
        turn = copy(self)
        lease = getattr(self, "_lease", None)
        if lease:
            lease.users += 1
        try:
            yield turn
        finally:
            if lease:
                lease.users -= 1
                await lease.close_if_idle()

    def replace_client(self, client):
        # Synchronous swap. The caller retires the previous transport only after
        # committing all settings, never in the middle of the change.
        previous = getattr(self, "_lease", None)
        if previous:
            previous.retired = True
        self.client = client
        self._lease = _Lease(client)
        self.support_tools = True
        return previous

    async def close(self):
        if lease := getattr(self, "_lease", None):
            lease.retired = True
            await lease.close_if_idle()

    async def launch_completion(self, messages, system):
        """One isolated JSON decision. Only an unavailable model can cause a retry."""
        from ...performance import Measurement

        async with self.pinned() as llm:
            endpoint = normalize_endpoint(llm.base_url)
            if (endpoint != GEMINI_API or llm.local_model or not llm.client.api_key
                    or normalize_endpoint(str(llm.client.base_url)) != endpoint):
                raise RuntimeError("Missing Gemini foreground connection")
            meter = Measurement("launch")
            try:
                models = launch_models(llm.model, endpoint)
                for index, model in enumerate(models):
                    options = gemini_options(endpoint, model, "launch")
                    meter.attempt(model, options.get("reasoning_effort", ""))
                    try:
                        response = await asyncio.wait_for(llm.client.chat.completions.create(
                            model=model, temperature=0.1, stream=False, response_format={"type": "json_object"},
                            messages=[{"role": "system", "content": system}, *messages], **options,
                        ), timeout=9 if index == 0 else 6)
                    except (asyncio.TimeoutError, APIError, httpx.TransportError) as exc:
                        code = getattr(exc, "status_code", None)
                        if index + 1 == len(models) or (code and code < 500 and code not in (400, 404, 408, 422, 429)):
                            raise
                        continue
                    meter.first()
                    meter.usage(getattr(response, "usage", None))
                    if len(response.choices) != 1 or response.choices[0].finish_reason != "stop":
                        raise ValueError("Incomplete launch response")
                    content = response.choices[0].message.content
                    if not isinstance(content, str) or len(content) > 600:
                        raise ValueError("Invalid launch response")
                    meter.finish(True)
                    return content
            finally:
                meter.finish(False)

    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        system: str = None,
        tools: List[Dict[str, Any]] | NotGiven = NOT_GIVEN,
    ) -> AsyncIterator[str | List[ChoiceDeltaToolCall]]:
        """
        Generates a chat completion using the OpenAI API asynchronously.

        Parameters:
        - messages (List[Dict[str, Any]]): The list of messages to send to the API.
        - system (str, optional): System prompt to use for this completion.
        - tools (List[Dict[str, str]], optional): List of tools to use for this completion.

        Yields:
        - str: The content of each chunk from the API response.
        - List[ChoiceDeltaToolCall]: The tool calls detected in the response.

        Raises:
        - APIConnectionError: When the server cannot be reached
        - RateLimitError: When a 429 status code is received
        - APIError: For other API-related errors
        """
        # A foreground client belongs to this model call through its final
        # fragment and any permitted retry. The UI may switch settings meanwhile.
        from ...companion_tools import grok_quick_turn, quick_turn
        from ...performance import Measurement, note_route

        client, endpoint = self.client, normalize_endpoint(self.base_url)
        temperature, configured = self.temperature, self.model
        automatic = task_budget.automatic_task()
        blocked = getattr(self, "connection_blocked", "")
        if blocked:
            if not automatic:
                yield {"proxy": "请先在设置中重新确认 CLIProxy 风险声明。",
                       "invalid": "角色连接文件无法读取，请恢复 connections.local.json 后重试。"}.get(
                           blocked, "请先在设置里填写当前服务的 API 密钥。")
            return
        if endpoint in (GEMINI_API, XAI_API) and not getattr(client, "api_key", ""):
            if not automatic:
                yield "请先在设置里填写当前服务的 API 密钥。"
            return
        vision = _turn_has_image(messages)
        task = automatic or ("vision" if vision else "chat")
        local = getattr(self, "local_model", False)
        if local or endpoint == XAI_API or endpoint in DEEPSEEK_ROOTS:
            # A previous turn may have used an audio-capable provider.
            # Keep ASR text and images but never forward WAV blocks here.
            messages = _local_messages(messages)
        if local:
            model = retry_model = configured
        else:
            model, retry_model = foreground_models(configured, endpoint, has_image=vision)
        if automatic:
            # Only switch the model when history stays on the same service.
            try:
                route = backend_api(automatic)
            except ValueError:
                return
            if local != getattr(route, "local_model", False):
                return
            # A client pinned before a provider switch cannot acquire the new
            # connection's permission to send private context to CLIProxy.
            if endpoint == DEFAULT_PROXY and route.url != endpoint + "/chat/completions":
                return
            if route.url == endpoint + "/chat/completions":
                model, retry_model = route.model, route.fallback or route.model
                if automatic == "watch" and not local:
                    model, retry_model = watch_reply_models(configured, endpoint, model, retry_model)
        elif not local and not vision and quick_turn() and quick_enabled(configured, endpoint):
            task, model = "quick", GEMINI_LITE

        # Select a model only for this request. Research and subsequent tool
        # results must still see the character's configured 4.7 connection.
        grok_chat = not local and not automatic and direct_grok(endpoint, model)
        grok_fast = (grok_chat and not vision and getattr(self, "grok_dual", False)
                     and direct_grok(endpoint, configured) and grok_quick_turn(client)
                     and bool(messages) and messages[-1].get("role") == "user")
        if grok_fast:
            task, model = "quick", "grok-4.3"
        note_route(task)
        meter = Measurement(task)
        messages_with_system = [{"role": "system", "content": system}, *messages] if system else messages
        available_tools = tools if self.support_tools else NOT_GIVEN
        commentary = automatic == "watch" and endpoint == GEMINI_API and model != retry_model
        # Cold loading a local model may take longer than the cloud deadline.
        # Stay on the chosen model and never double-submit a slow local turn.
        plans = ((model, {}, 90.0),) if local else (
            (model, gemini_options(endpoint, model, task), min(FIRST_CHUNK_TIMEOUT, 14.) if commentary else FIRST_CHUNK_TIMEOUT),
            (retry_model, gemini_options(endpoint, retry_model, "chat" if task == "quick" else task),
             RETRY_FIRST_CHUNK_TIMEOUT),
        )
        if grok_chat:
            # The SDK's normal 25s read deadline would still abandon a valid
            # slow first response even when the outer wait_for allows longer.
            options = {"reasoning_effort": "none" if grok_fast else "low", "timeout": GROK_FIRST_CHUNK_TIMEOUT}
            if self.support_tools and tools:
                # A lookup can withdraw all remaining tools for this turn.
                options["parallel_tool_calls"] = False
            plans = ((model, options, GROK_FIRST_CHUNK_TIMEOUT),)
        loop = asyncio.get_running_loop()
        received = False
        try:
            for attempt, (use_model, options, timeout) in enumerate(plans):
                if endpoint in DEEPSEEK_ROOTS and available_tools:
                    # DeepSeek thinking with tools requires replaying reasoning
                    # across turns. The companion stores only visible replies.
                    options = {"extra_body": {"thinking": {"type": "disabled"}}}
                if not await task_budget.allow_stream():
                    return
                if not attempt and task == "quick" and not grok_chat:
                    timeout = min(timeout, 6.0)
                meter.attempt(use_model, options.get("reasoning_effort", ""))
                deadline = loop.time() + timeout
                stream = None
                pending = {}
                finish_reason = None
                try:
                    stream = await asyncio.wait_for(
                        client.chat.completions.create(
                            messages=messages_with_system, model=use_model, stream=True,
                            temperature=temperature, tools=available_tools, **options,
                            **({"stream_options": {"include_usage": True}} if endpoint == GEMINI_API else {}),
                        ),
                        timeout=timeout,
                    )
                    it = stream.__aiter__()
                    while True:
                        remaining = 25.0 if received else max(0.0, deadline - loop.time())
                        try:
                            chunk = await asyncio.wait_for(it.__anext__(), timeout=remaining)
                        except StopAsyncIteration:
                            break
                        meter.usage(getattr(chunk, "usage", None))
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        finish_reason = getattr(choice, "finish_reason", None) or finish_reason
                        delta = choice.delta
                        fragments = getattr(delta, "tool_calls", None) or ()
                        content = getattr(delta, "content", None)
                        if not received:
                            # Role, empty usage chunks and whitespace cannot prolong
                            # the initial deadline or count as a useful response.
                            if not ((isinstance(content, str) and content.strip()) or fragments):
                                if finish_reason:
                                    break
                                continue
                            received = True
                            meter.first()
                        if content:
                            yield content
                        for fragment in fragments:
                            index = getattr(fragment, "index", None) or 0
                            call = pending.setdefault(index, {
                                "index": index, "id": "", "type": "function",
                                "function": {"name": "", "arguments": ""},
                            })
                            for attr in ("id", "type"):
                                value = getattr(fragment, attr, None)
                                if value:
                                    call[attr] = value
                            extra = getattr(fragment, "extra_content", None)
                            if isinstance(extra, dict):
                                call["extra_content"] = extra
                            fn = getattr(fragment, "function", None)
                            if getattr(fn, "name", None):
                                call["function"]["name"] = fn.name
                            if getattr(fn, "arguments", None):
                                call["function"]["arguments"] += fn.arguments
                        if finish_reason:
                            break
                except (asyncio.TimeoutError, APIError, httpx.TransportError) as exc:
                    if grok_chat and isinstance(exc, (asyncio.TimeoutError, APITimeoutError, httpx.TimeoutException)):
                        logger.warning("Grok 回复超时，未重发本轮请求")
                        if not received:
                            yield "模型响应超时，请稍后再试。"
                        return
                    if local:
                        if isinstance(exc, asyncio.TimeoutError):
                            if not automatic and not received:
                                yield "本机模型响应超时，请检查模型是否已加载。"
                            return
                        raise
                    if isinstance(exc, APIStatusError) and exc.status_code < 500:
                        # An unavailable model or unsupported parameter may fall back
                        # once on the same service, before a single useful fragment.
                        if not (commentary and not received and not attempt and exc.status_code in (400, 404, 422)):
                            raise
                    if "does not support tools" in str(exc):
                        raise
                    if received or attempt + 1 == len(plans):
                        if isinstance(exc, asyncio.TimeoutError):
                            logger.warning("流式响应超时，已忽略不完整的工具调用")
                            return
                        raise
                    logger.warning("首段请求失败 ({})，重试一次", type(exc).__name__)
                    continue
                finally:
                    if stream is not None:
                        try:
                            await stream.close()
                        except Exception as exc:
                            logger.debug("关闭响应流失败 ({})", type(exc).__name__)
                # Never execute partial tool arguments on cancellation, truncation
                # or a failed download. Close the transport before tool execution.
                if not received and not finish_reason and attempt + 1 < len(plans):
                    continue
                success = received and finish_reason not in ("length", "content_filter")
                if pending and not _valid_tools(pending, finish_reason):
                    success = False
                    logger.warning("工具参数或结束标志不完整，已忽略本轮操作")
                meter.finish(success)
                if success and pending:
                    yield [ToolCallObject.from_dict(pending[idx]) for idx in sorted(pending)]
                elif pending and not automatic:
                    yield "这次工具请求不完整，没有执行操作。"
                elif not received and not automatic:
                    yield "这次没有收到有效回复，请稍后再试。"
                return
        except (APIConnectionError, httpx.TransportError):
            logger.warning("模型连接失败")
            if not automatic:
                yield "模型连接失败，请检查网络或接口设置。"
        except RateLimitError:
            logger.warning("模型请求限流")
            if not automatic:
                yield "模型请求已限流，请稍后再试。"
        except APIError as exc:
            unsupported = "does not support tools" in str(exc)
            if local:
                message = str(exc).lower()
                unsupported = (not received and bool(available_tools) and
                               getattr(exc, "status_code", None) in (400, 422) and
                               "tool" in message and any(word in message for word in
                               ("not support", "unsupported", "not available", "not allowed", "not enabled")))
            if unsupported:
                if self.client is client:
                    self.support_tools = False
                yield "__API_NOT_SUPPORT_TOOLS__"
                return
            logger.warning("模型请求失败 ({}, HTTP {})", type(exc).__name__, getattr(exc, "status_code", None))
            if not automatic:
                if local and vision and getattr(exc, "status_code", None) in (400, 422):
                    yield "本机模型未能处理图片，请检查是否支持视觉输入。"
                else:
                    yield "模型请求失败，请检查接口、模型和密钥。"
        finally:
            meter.finish(False)
