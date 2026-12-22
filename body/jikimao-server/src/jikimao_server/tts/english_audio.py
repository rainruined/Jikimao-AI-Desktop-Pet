"""Pitch-preserving playback rate for local PCM workers."""
import numpy as np


def adjust_speed(samples, speed):
    if speed == 1.0:
        return samples
    # Pad the last WSOLA frame to preserve word endings.
    from audiotsm import wsola
    from audiotsm.io.array import ArrayReader, ArrayWriter

    reader = ArrayReader(np.pad(samples, (0, 3072))[None, :])
    writer = ArrayWriter(1)
    wsola(1, speed=speed).run(reader, writer)
    return writer.data[0, :round(samples.size / speed) + 192]
