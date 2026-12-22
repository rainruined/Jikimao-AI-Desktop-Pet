import base64
from pydub import AudioSegment
from pydub.utils import make_chunks
from ..agent.output_types import Actions
from ..agent.output_types import DisplayText
from ..conversation_language import current_language
from .. import jikimao_desktop_audio
from .. import jikimao_voiceprint


def zh_first(text):
    """Only the legacy default changes Japanese-first data to Chinese-first display."""
    if not isinstance(text, str) or "\n" not in text or text.lstrip().startswith("<"):
        return text
    first, second = (s.strip() for s in text.split("\n", 1))
    if not first or not second:
        return first or second
    if current_language() == "default":
        return second + "\n" + first
    return first + "\n" + second


def _get_volume_by_chunks(audio: AudioSegment, chunk_length_ms: int) -> list:
    """
    Calculate the normalized volume (RMS) for each chunk of the audio.

    Parameters:
        audio (AudioSegment): The audio segment to process.
        chunk_length_ms (int): The length of each audio chunk in milliseconds.

    Returns:
        list: Normalized volumes for each chunk.
    """
    chunks = make_chunks(audio, chunk_length_ms)
    volumes = [chunk.rms for chunk in chunks]
    max_volume = max(volumes)
    if max_volume == 0:
        raise ValueError("Audio is empty or all zero.")
    return [volume / max_volume for volume in volumes]


def prepare_audio_payload(
    audio_path: str | None,
    chunk_length_ms: int = 20,
    display_text: DisplayText = None,
    actions: Actions = None,
    forwarded: bool = False,
    *,
    spoken_text: str | None = None,
) -> dict[str, any]:
    """
    Prepares the audio payload for sending to a broadcast endpoint.
    If audio_path is None, returns a payload with audio=None for silent display.

    Parameters:
        audio_path (str | None): The path to the audio file to be processed, or None for silent display
        chunk_length_ms (int): The length of each audio chunk in milliseconds
        display_text (DisplayText, optional): Text to be displayed with the audio
        actions (Actions, optional): Actions associated with the audio
        spoken_text: text sent to the selected voice, for local echo detection only

    Returns:
        dict: The audio payload to be sent
    """
    if isinstance(display_text, DisplayText):
        display_text = display_text.to_dict()
    raw_text = display_text.get("text", "") if isinstance(display_text, dict) else ""
    if isinstance(display_text, dict) and not forwarded:
        display_text = dict(display_text, text=zh_first(display_text.get("text")))

    if not audio_path:
        # Return payload for silent display
        return {
            "type": "audio",
            "audio": None,
            "volumes": [],
            "slice_length": chunk_length_ms,
            "display_text": display_text,
            "actions": actions.to_dict() if actions else None,
            "forwarded": forwarded,
        }

    try:
        with open(audio_path, "rb") as stream:
            audio = AudioSegment.from_file(stream, format="wav" if str(audio_path).lower().endswith(".wav") else None)
        with audio.export(format="wav") as output:
            audio_bytes = output.read()
    except Exception as e:
        raise ValueError(
            f"Error loading or converting generated audio file to wav file '{audio_path}': {e}"
        )
    audio_base64 = base64.b64encode(audio_bytes).decode("utf-8")
    volumes = _get_volume_by_chunks(audio, chunk_length_ms)
    if not forwarded:
        # 极其猫补丁：她这段话要从扬声器放出来了，听桌面声音时把这段剪掉（见 jikimao_desktop_audio），
        # 同时记录她的播音时段与自身声纹，防止外放声音漏回麦克风被当成旁人搭话（见 jikimao_voiceprint）
        dur_sec = len(audio) / 1000.0
        jikimao_desktop_audio.note_pet_audio(dur_sec)
        # The selected voice can be reading the second row. Track its actual
        # words for echo detection while keeping the display unchanged.
        if spoken_text:
            rows = spoken_text.splitlines()
            if len(rows) == 2 and current_language() == "zh-ja":
                rows.reverse()  # Bilingual synthesis accepts Japanese first.
            raw_text = " ".join(rows).strip()
        jikimao_voiceprint.note_pet_speech(audio_bytes, dur_sec, raw_text)

    payload = {
        "type": "audio",
        "audio": audio_base64,
        "volumes": volumes,
        "slice_length": chunk_length_ms,
        "display_text": display_text,
        "actions": actions.to_dict() if actions else None,
        "forwarded": forwarded,
    }

    return payload


# Example usage:
# payload, duration = prepare_audio_payload("path/to/audio.mp3", display_text="Hello", expression_list=[0,1,2])
