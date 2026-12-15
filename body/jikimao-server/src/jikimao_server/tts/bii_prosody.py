"""Opt-in timing and pitch phrasing for VOICEVOX's 猫使ビィ speaking styles."""
from .voicevox_tts import TTSEngine as Voicevox


BII_STYLES = frozenset({"58", "59", "60", "112"})
PREVIEW_LINE = "ねえ、今の見た？　もう一回、見てみよっか。"
_SOFT_ENDINGS = frozenset(("ネ", "ヨ", "ナ", "ノ", "ニャ", "カ", "ワ"))


def shape_phrases(phrases):
    """Edit only the engine's per-utterance query. Preserve accent positions and voicing."""
    for index, phrase in enumerate(phrases):
        moras = phrase.get("moras") or []
        if not moras:
            continue
        pause = phrase.get("pause_mora")
        question = phrase.get("is_interrogative")
        boundary = bool(pause) or index == len(phrases) - 1
        short_lead = index <= 1 and len(moras) <= 3 and bool(pause)
        if pause:
            # Long commas after interjections can otherwise rival the length of the line.
            duration = pause.get("vowel_length", 0)
            knee = .17 if short_lead and not question else .23
            if duration > knee:
                pause["vowel_length"] = min(.38, knee + (duration - knee) * .32)

        for position, mora in enumerate(moras, 1):
            length = mora.get("vowel_length", 0)
            final = boundary and position == len(moras)
            accented = position == phrase.get("accent")
            if short_lead and length > .195:
                length = .195 + (length - .195) * .55
            if length > 0:
                if final and not question:
                    if length > .18:
                        length = .18 + (length - .18) * .60
                    elif .085 < length < .14 and mora.get("text") in _SOFT_ENDINGS:
                        length *= 1.05
                elif not final and len(moras) >= 3:
                    length *= 1.035 if accented else .96
                mora["vowel_length"] = length

            # Zero denotes an unvoiced mora. Leave question endings to VOICEVOX's
            # interrogative upspeak, avoiding two successive upward bends.
            pitch = mora.get("pitch", 0)
            if pitch <= 0 or len(moras) == 1 or (final and question):
                continue
            if final and mora.get("text") in _SOFT_ENDINGS:
                # Ease steep drops on sentence-ending particles without flattening the accent.
                previous = moras[-2].get("pitch", 0)
                if previous > pitch:
                    mora["pitch"] += min(.055, (previous - pitch) * .20)
            elif accented and not final:
                mora["pitch"] += .018
            elif position == 1 and index > 0 and phrases[index - 1].get("pause_mora"):
                mora["pitch"] += .014


class ConversationalBii(Voicevox):
    """Same speaker, reader, pooling and cancellation as the original VOICEVOX path."""

    def _configure_query(self, query):
        super()._configure_query(query)
        if str(self.speaker) in BII_STYLES:
            shape_phrases(query.get("accent_phrases") or [])
