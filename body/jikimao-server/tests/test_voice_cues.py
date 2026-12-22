"""Synthesized 16 kHz signals only. No microphone, models or captured audio."""
import unittest

import numpy as np

from jikimao_server.voice_cues import describe


def voice(start, end, seconds=1.0):
    t = np.arange(round(seconds * 16000)) / 16000
    phase = np.cumsum(np.linspace(start, end, t.size)) * (2 * np.pi / 16000)
    envelope = 0.18 + 0.04 * np.cos(2 * np.pi * 4 * t)
    waves = np.sin(phase) + 0.4 * np.sin(2 * phase) + 0.12 * np.sin(3 * phase)
    return (envelope * waves).astype(np.float32)


class VoiceCues(unittest.TestCase):
    def test_sustained_rise_and_fall_do_not_depend_on_loudness(self):
        for seconds in (0.6, 1., 2.):
            with self.subTest(seconds=seconds):
                rising = voice(116, 205, seconds)
                before = rising.copy()
                self.assertEqual(describe(rising), "Pitch rose noticeably.")
                np.testing.assert_array_equal(rising, before)
                self.assertEqual(describe(voice(214, 130, seconds) * 0.25), "Pitch fell noticeably.")
        self.assertEqual(describe(voice(142, 149)), "")
        self.assertEqual(describe(voice(160, 160) * np.linspace(0.1, 1, 16000)), "")

    def test_only_a_long_quiet_gap_flanked_by_voiced_segments_counts(self):
        first, last = voice(115, 126, 0.45), voice(195, 208, 0.42)
        gap = np.zeros(16000)
        self.assertEqual(describe(np.r_[first, gap, last]), "There was a long pause between voiced sounds.")
        self.assertEqual(describe(np.r_[first, gap[:4000], last]), "")
        self.assertEqual(describe(np.r_[gap, first, gap]), "")
        noise = np.random.default_rng(9).normal(0, 0.07, 16000)
        self.assertEqual(describe(np.r_[first, noise, last]), "")
        hum = 0.15 * np.sin(2 * np.pi * 100 * np.arange(16000) / 16000)
        self.assertEqual(describe(np.r_[hum, gap, hum]), "")

    def test_both_notes_use_one_fixed_vocabulary(self):
        clip = np.r_[voice(160, 160), np.zeros(16000), voice(115, 207)]
        clip += np.random.default_rng(1).normal(0, 0.002, clip.size)
        self.assertEqual(describe(clip), "Pitch rose noticeably. There was a long pause between voiced sounds.")

    def test_reject_noise_discontinuous_pitches_and_insufficient_evidence(self):
        rng = np.random.default_rng(123)
        clicks = np.zeros(32000)
        clicks[rng.choice(32000, 113, replace=False)] = 0.6
        for signal in (rng.normal(0, 0.1, 32000), clicks, np.zeros(16000), np.full(16000, 0.1),
                       voice(120, 250, 0.25), voice(120, 250) * 0.001, voice(600, 980),
                       np.r_[voice(120, 120, 0.55), voice(240, 240, 0.55)]):
            self.assertEqual(describe(signal), "")

    def test_malformed_audio_returns_no_note(self):
        for bad in (None, "test", [], np.zeros((16000, 1)), np.zeros(16000, dtype=np.int16),
                    np.zeros(16000 * 46), np.ones(16000), voice(120, 220) * 10,
                    np.r_[voice(120, 220), np.inf], np.r_[voice(120, 220), np.nan]):
            self.assertEqual(describe(bad), "")
