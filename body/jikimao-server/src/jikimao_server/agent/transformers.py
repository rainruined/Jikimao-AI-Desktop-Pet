from dataclasses import replace
from typing import AsyncIterator, Tuple, Callable, List, Union, Dict, Any
from functools import wraps
import re
from .output_types import Actions, SentenceOutput, DisplayText
from ..utils.tts_preprocessor import tts_filter as filter_text
from ..live2d_model import Live2dModel
from ..config_manager import TTSPreprocessorConfig
from ..expression_tags import normalize_tags, strip_tags
from ..utils.sentence_divider import BILINGUAL_MARKER, SentenceDivider
from ..utils.sentence_divider import SentenceWithTags, TagState
from .. import jikimao_tts_prefetch
from loguru import logger


def sentence_divider(
    faster_first_response: bool = True,
    segment_method: str = "pysbd",
    valid_tags: List[str] = None,
):
    """
    Decorator that transforms token stream into sentences with tags

    Args:
        faster_first_response: bool - Whether to enable faster first response
        segment_method: str - Method for sentence segmentation
        valid_tags: List[str] - List of valid tags to process
    """

    def decorator(
        func: Callable[
            ..., AsyncIterator[Union[str, Dict[str, Any]]]
        ],  # Expects str or dict
    ) -> Callable[
        ..., AsyncIterator[Union[SentenceWithTags, Dict[str, Any]]]
    ]:  # Yields SentenceWithTags or dict
        @wraps(func)
        async def wrapper(
            *args, **kwargs
        ) -> AsyncIterator[Union[SentenceWithTags, Dict[str, Any]]]:
            divider = SentenceDivider(
                faster_first_response=faster_first_response,
                segment_method=segment_method,
                valid_tags=valid_tags or [],
            )
            stream_from_func = func(*args, **kwargs)

            # Process the mixed stream using the updated SentenceDivider
            async for item in divider.process_stream(stream_from_func):
                yield item  # Yield either SentenceWithTags or dict
            # Flushing is handled within divider.process_stream

        return wrapper

    return decorator


def actions_extractor(live2d_model: Live2dModel):
    """
    Decorator that extracts actions from sentences, passing through dicts.
    """

    def decorator(
        func: Callable[
            ..., AsyncIterator[Union[SentenceWithTags, Dict[str, Any]]]
        ],  # Input type hint
    ) -> Callable[
        ..., AsyncIterator[Union[Tuple[SentenceWithTags, Actions], Dict[str, Any]]]
    ]:  # Output type hint
        @wraps(func)
        async def wrapper(
            *args, **kwargs
        ) -> AsyncIterator[
            Union[Tuple[SentenceWithTags, Actions], Dict[str, Any]]
        ]:  # Yield type hint
            stream = func(*args, **kwargs)
            pending = None
            async for item in stream:
                # The legacy divider drops the newline after a standalone word.
                # Only a following language marker confirms a bare action label.
                if pending:
                    original, control = pending
                    pending = None
                    if isinstance(item, SentenceWithTags) and BILINGUAL_MARKER.match(item.text):
                        item = replace(item, text=control + item.text)
                    else:
                        yield original, Actions()
                if isinstance(item, SentenceWithTags):
                    sentence = item
                    actions = Actions()
                    # Only extract emotions for non-tag text
                    if not any(
                        tag.state in [TagState.START, TagState.END]
                        for tag in sentence.tags
                    ):
                        # Extract from a canonical tag before removing it. An action-only
                        # fragment must reach display_processor to attach to the next line.
                        if re.fullmatch(r"[\w-]{1,64}", sentence.text):
                            control = normalize_tags(sentence.text + "\n", live2d_model).rstrip("\n")
                            if control != sentence.text:
                                pending = sentence, control
                                continue
                        normalized = normalize_tags(sentence.text, live2d_model)
                        expressions = live2d_model.extract_emotion(normalized)
                        if expressions:
                            actions.expressions = expressions
                        cleaned = strip_tags(normalized, live2d_model)
                        if cleaned != sentence.text:
                            sentence = replace(sentence, text=cleaned)
                    yield sentence, actions  # Yield the tuple
                elif isinstance(item, dict):
                    # Pass through dictionaries
                    yield item
                else:
                    logger.warning(
                        f"actions_extractor received unexpected type: {type(item)}"
                    )
            if pending:
                yield pending[0], Actions()

        return wrapper

    return decorator


def display_processor():
    """
    Decorator that processes text for display, passing through dicts.
    """

    def decorator(
        func: Callable[
            ..., AsyncIterator[Union[Tuple[SentenceWithTags, Actions], Dict[str, Any]]]
        ],
    ) -> Callable[
        ...,
        AsyncIterator[
            Union[Tuple[SentenceWithTags, DisplayText, Actions], Dict[str, Any]]
        ],
    ]:
        @wraps(func)
        async def wrapper(*args, **kwargs):
            stream = func(*args, **kwargs)
            # 极其猫补丁：双语字幕
            # 模型按「【日】…」「【中】…」输出，日语念出来，中文只当字幕。
            # 坑：一行里常有好几句，分句器切开后只有第一句带标记，后面几句是「裸」的。
            # 以前裸句一律当日语 → 中文句子被送进 VOICEVOX，用日语读音念汉字，听起来像中文。
            # 现在：裸句沿用上一个标记的语言，再用假名兜底判断（见 _classify）。
            ja_queue = []  # [(sentence, 日语文本, actions)]
            zh_queue = []  # [(sentence, 中文文本, actions)]
            yielded_ja = False
            lang = {"kind": "ja"}  # 最近一次确定的语言，裸句跟着它走
            MARKER = BILINGUAL_MARKER
            next_kind = None
            next_actions = None
            KANA = re.compile(r"[぀-ヿㇰ-ㇿ]")
            HAN = re.compile(r"[一-鿿]")

            def _clean(body):
                # 清掉模型漏出来的内部标记，例如 【Z_SHOW_LAST_IMAGE】
                body = re.sub(r"[【\[]\s*(?:Z_[^】\]]*|silent\s*)[】\]]", "", body, flags=re.I)
                body = MARKER.sub("", body)
                return body.strip().strip("{}<>,，、 ").strip()

            def _classify(kind, body):
                """有假名 → 日语（中文里不会有假名）；
                没假名但有 4 个以上汉字 → 中文（日语口语几乎不会整句只有汉字）；
                其余很短的（「喵！」「了解！」）→ 跟随标记 / 上一句的语言。"""
                if KANA.search(body):
                    return "ja"
                if len(HAN.findall(body)) >= 4:
                    return "zh"
                return kind

            def _drain():
                """把队列里剩下的都拿出来：先配对，再放没配到中文的日语；
                到目前为止一句日语都没出过（模型直接说中文）时，中文只显示、不念 ——
                第一行留空，tts_filter 只念第一行，空的就走无声显示。
                返回 [(sentence, DisplayText, actions, 是否日语)]。"""
                outs = []
                while ja_queue:
                    s, t, a = ja_queue.pop(0)
                    z = zh_queue.pop(0)[1] if zh_queue else ""
                    if z == t:
                        z = ""
                    outs.append((s, DisplayText(text=t + ("\n" + z if z else "")), a, True))
                if not yielded_ja and not outs:
                    last = None
                    for s, z, a in zh_queue:
                        if z != last:  # 两行写了同一句中文时只显示一次
                            outs.append((s, DisplayText(text="\n" + z), a, False))
                        last = z
                zh_queue.clear()
                return outs

            def _split_bilingual(raw):
                nonlocal next_kind
                pieces = MARKER.split(raw)
                # pieces[0] 是第一个标记之前的文字（裸句），之后是 (标记, 正文) 成对出现
                segs = [(None, pieces[0])]
                segs += [(pieces[i].lower(), pieces[i + 1]) for i in range(1, len(pieces) - 1, 2)]
                out = []
                for marker, body in segs:
                    body = _clean(body)
                    if marker is not None:
                        next_kind = "zh" if marker in ("中", "zh") else "ja"
                    if not body:
                        continue
                    # Explicit markers win over script guessing. A translation can
                    # include kana and a Japanese line can consist solely of kanji.
                    lang["kind"] = next_kind or _classify(lang["kind"], body)
                    next_kind = None
                    out.append((lang["kind"], body))
                return out

            async for item in stream:
                if (
                    isinstance(item, tuple)
                    and len(item) == 2
                    and isinstance(item[0], SentenceWithTags)
                ):
                    sentence, actions = item
                    if any(tag.name == "think" for tag in sentence.tags):
                        continue
                    # Only the model's action tags are controls. Keep ordinary
                    # bracketed text and language markers such as [ JA ] intact.
                    parts = _split_bilingual(sentence.text)
                    if not parts:
                        if actions.expressions:
                            next_actions = actions
                        continue
                    if next_actions and not actions.expressions:
                        actions = next_actions
                    next_actions = None
                    for kind, body in parts:
                        # 极其猫补丁：过滤仅剩标点的碎片（如被拆出来的「？」），不让它顶掉中日队列配对
                        if not re.search(r"[0-9a-zA-Z\u3040-\u30ff\u4e00-\u9fff]", body):
                            if kind == "zh" and zh_queue:
                                s0, b0, a0 = zh_queue[-1]
                                zh_queue[-1] = (s0, b0 + body, a0)
                            # Japanese text was already submitted for synthesis.
                            # A detached punctuation token must not change its key.
                            continue
                        if kind == "zh":
                            zh_queue.append((sentence, body, actions))
                        else:
                            ja_queue.append((sentence, body, actions))
                            yield {"type": jikimao_tts_prefetch.JKM_PREFETCH, "text": body,
                                   "expression": jikimao_tts_prefetch.first_expression(actions)}

                    while ja_queue and zh_queue:
                        s, t, a = ja_queue.pop(0)
                        z = zh_queue.pop(0)[1]
                        if z == t:
                            z = ""
                        yielded_ja = True
                        yield s, DisplayText(text=t + ("\n" + z if z else "")), a
                    continue

                if isinstance(item, dict):
                    if item.get("type") == "tool_call_status":
                        # Only a tool boundary ends the current bilingual turn.
                        for s, display, actions, _ in _drain():
                            yield s, display, actions
                        yielded_ja = False
                        lang["kind"] = "ja"
                        next_kind = next_actions = None
                    yield item
                else:
                    logger.warning(
                        f"display_processor received unexpected type: {type(item)}"
                    )

            # 流结束：同样把剩下的放出去
            for out in _drain():
                yielded_ja = yielded_ja or bool(out[3])
                yield out[0], out[1], out[2]

        return wrapper

    return decorator


def tts_filter(
    tts_preprocessor_config: TTSPreprocessorConfig = None,
):
    """
    Decorator that filters text for TTS, passing through dicts.
    Skips TTS for think tag content.
    """

    def decorator(
        func: Callable[
            ...,
            AsyncIterator[
                Union[Tuple[SentenceWithTags, DisplayText, Actions], Dict[str, Any]]
            ],
        ],  # Input type hint
    ) -> Callable[
        ..., AsyncIterator[Union[SentenceOutput, Dict[str, Any]]]
    ]:  # Output type hint
        @wraps(func)
        async def wrapper(
            *args, **kwargs
        ) -> AsyncIterator[Union[SentenceOutput, Dict[str, Any]]]:  # Yield type hint
            stream = func(*args, **kwargs)
            config = tts_preprocessor_config or TTSPreprocessorConfig(
                remove_special_char=False,
                translator_config={"translate_audio": False, "translate_provider": "deeplx"},
            )

            def filtered(text: str) -> str:
                # The same normalization is the key shared by start() and take().
                return filter_text(
                    text=text,
                    remove_special_char=config.remove_special_char,
                    ignore_brackets=config.ignore_brackets,
                    ignore_parentheses=config.ignore_parentheses,
                    ignore_asterisks=config.ignore_asterisks,
                    ignore_angle_brackets=config.ignore_angle_brackets,
                )

            async for item in stream:
                if (
                    isinstance(item, tuple)
                    and len(item) == 3
                    and isinstance(item[1], DisplayText)
                ):
                    sentence, display, actions = item
                    # These rows already have assigned languages. A one-word
                    # answer such as "Happy" is dialogue, not a line prefix.
                    cleaned = "\n".join(strip_tags(row) for row in display.text.split("\n"))
                    if cleaned != display.text:
                        if not cleaned.strip():
                            continue
                        display = replace(display, text=cleaned)
                    if any(tag.name == "think" for tag in sentence.tags):
                        tts = ""
                    else:
                        # The hybrid voice uses the newline to route each language.
                        # Filter one row at a time so whitespace cleanup cannot erase it.
                        spoken = jikimao_tts_prefetch.spoken_line(display.text)
                        tts = "\n".join(filtered(row) for row in spoken.split("\n"))

                    yield SentenceOutput(
                        display_text=display,
                        tts_text=tts,
                        actions=actions,
                    )
                elif isinstance(item, dict):
                    if item.get("type") == jikimao_tts_prefetch.JKM_PREFETCH:
                        # Only a confirmed first row can be prefetched. Keep its
                        # normalization identical to the eventual spoken text.
                        raw = item.get("text")
                        if isinstance(raw, str) and "\n" not in raw and "\r" not in raw:
                            clean = strip_tags(raw).strip()
                            if clean:
                                jikimao_tts_prefetch.start(filtered(clean), item.get("expression"))
                        continue
                    # Pass through dictionaries
                    yield item
                else:
                    logger.warning(f"tts_filter received unexpected type: {type(item)}")

        return wrapper

    return decorator
