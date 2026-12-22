"""Conservative acoustic notes for one decoded 16 kHz mono microphone turn."""

import numpy as np

# Four-sample averages give 4 kHz for pitch tracking. 50 ms frames every 25 ms
# contain at least three cycles at the bottom of the supported pitch range.
_FRAME = 200
_HOP = 100
_RISE = "Pitch rose noticeably."
_FALL = "Pitch fell noticeably."
_PAUSE = "There was a long pause between voiced sounds."


def _pitch(frame):
    """First strong peak of autocorrelation normalized for the overlapping energy."""
    corr = np.correlate(frame, frame, "full")[_FRAME - 1:_FRAME + 58]
    energy = np.empty(_FRAME + 1)
    energy[0] = 0
    np.cumsum(frame * frame, out=energy[1:])
    lags = np.arange(corr.size)
    score = 2 * corr / (energy[_FRAME - lags] + energy[-1] - energy[lags])
    peaks = np.flatnonzero((score[1:-1] > score[:-2]) & (score[1:-1] >= score[2:])) + 1
    if not peaks.size:
        return 0.0
    # Prefer the fundamental over integer multiples. Reject out-of-range tones
    # rather than reporting one of their lower subharmonics.
    candidates = peaks[score[peaks] >= max(0.74, 0.92 * score[peaks].max())]
    if not candidates.size or not 10 <= candidates[0] <= 56:
        return 0.0
    lag = candidates[0]
    a, b, c = score[lag - 1:lag + 2]
    offset = 0.5 * (a - c) / (a - 2 * b + c)
    return 4000 / (lag + offset)


def _contour(pitches, voiced):
    # Use a continuous voiced stretch. Do not compare across pauses, isolated
    # tones or octave jumps that commonly signal a pitch-tracking error.
    hz = pitches[voiced]
    breaks = (np.diff(voiced) > 3) | (np.abs(np.diff(np.log2(hz))) > 0.25)
    for part in reversed(np.split(hz, np.flatnonzero(breaks) + 1)):
        if len(part) < 16:
            continue
        # Test the ending, then a slower glide across the whole stretch. Four
        # median estimates must agree on direction over at least four semitones.
        for window in ((part[-32:], part) if len(part) > 32 else (part,)):
            medians = [np.median(group) for group in np.array_split(window, 4)]
            steps = 12 * np.diff(np.log2(medians))
            if np.all(steps > 0.3) and steps.sum() >= 4:
                return _RISE
            if np.all(steps < -0.3) and steps.sum() <= -4:
                return _FALL
        break
    return ""


def _pause(levels, threshold, pitches):
    # Count actual quiet frames, not simply the absence of a pitch estimate.
    def voiced(start, end):
        part = pitches[start:end]
        mask = part > 0
        if np.count_nonzero(mask) < 8:
            return False
        # Reject a steady hum or a beep interrupted by silence. Ignore a
        # partial frame at either edge when checking for natural variation.
        hz = np.sort(part[mask])
        volume = np.sort(levels[start:end][mask])
        return hz[-2] > 1.02 * hz[1] or volume[-2] > 1.12 * volume[1]

    edges = np.diff(np.r_[False, levels < threshold, False].astype(np.int8))
    for start, end in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
        if end - start >= 28 and voiced(max(0, start - 16), start) and voiced(end, end + 16):
            return _PAUSE
    return ""


def describe(audio) -> str:
    """Return only fixed observations, or an empty string for uncertain input."""
    if (not isinstance(audio, np.ndarray) or audio.ndim != 1 or audio.dtype.kind != "f"
            or not 8000 <= audio.size <= 45 * 16000):
        return ""
    try:
        with np.errstate(all="ignore"):
            samples = np.asarray(audio, dtype=np.float32)
            peak = np.max(np.abs(samples))
            if not 0.01 <= peak <= 1.0 or np.mean(np.abs(samples) >= 0.995) > 0.025:
                return ""
            track = samples[:samples.size // 4 * 4].reshape(-1, 4).mean(axis=1)
            frames = np.lib.stride_tricks.sliding_window_view(track, _FRAME)[::_HOP]
            frames = frames - frames.mean(axis=1, keepdims=True)
            levels = np.sqrt(np.mean(frames * frames, axis=1))
            reference = np.percentile(levels, 95)
            active = np.flatnonzero(levels >= max(0.005, reference * 0.12))
            if len(active) < 16:
                return ""
            pitches = np.zeros(len(frames))
            for i in active:
                pitches[i] = _pitch(frames[i])
            voiced = np.flatnonzero(pitches)
            if len(voiced) < max(16, len(active) * 0.48):
                return ""
            pitch = _contour(pitches, voiced)
            pause = _pause(levels, max(0.001, reference * 0.045), pitches)
            return " ".join(cue for cue in (pitch, pause) if cue)
    except (ValueError, TypeError, OverflowError, FloatingPointError):
        return ""
