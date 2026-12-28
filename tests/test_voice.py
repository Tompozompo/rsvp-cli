from pathlib import Path
from unittest import mock

import numpy as np
import pytest

from rsvp.text import tokenize
from rsvp.voice import PiperVoice, _fit, _piper_label, available_voices


def test_piper_label_formats_dashes():
    assert _piper_label("en_US-unknown-high") == "en_US · unknown · high"


def test_curated_voice_has_short_label():
    assert _piper_label("en_GB-cori-high") == "cori (GB)"


def test_available_voices_is_curated_shortlist_in_order(tmp_path):
    for stem in ("en_US-amy-medium", "en_GB-cori-high", "en_US-ryan-high", "en_US-lessac-high"):
        (tmp_path / f"{stem}.onnx").write_bytes(b"")
    ids = [v["id"] for v in available_voices(tmp_path) if v["engine"] == "piper"]
    assert ids == ["piper:en_GB-cori-high", "piper:en_US-lessac-high", "piper:en_US-ryan-high"]


def test_available_voices_single_espeak_fallback(tmp_path):
    voices = available_voices(tmp_path)
    espeak = [v for v in voices if v["engine"] == "espeak"]
    assert len(espeak) == 1
    assert espeak[0]["id"] == "espeak:gmw/en-US"
    assert voices[0]["engine"] == "espeak"


def test_fit_resamples_anchors():
    assert _fit([0.0, 100.0, 200.0], 5) == [0.0, 0.0, 100.0, 200.0, 200.0]
    assert _fit([], 3) == [0.0, 0.0, 0.0]
    assert _fit([5.0], 0) == []


class _ScalingStretcher:
    def __init__(self):
        self.ratios = []

    def stretch(self, pcm, sample_rate, ratio):
        self.ratios.append(ratio)
        return pcm[: int(len(pcm) * ratio)]


def _bare_piper(stretcher):
    voice = object.__new__(PiperVoice)
    voice.sample_rate = 1000
    voice._stretcher = stretcher
    return voice


def test_time_fit_stretches_to_target_wpm():
    stretcher = _ScalingStretcher()
    voice = _bare_piper(stretcher)
    pcm = np.zeros(2000, dtype=np.int16)
    times = [0.0, 500.0, 1000.0]
    pcm_out, times_out = voice._time_fit(pcm, times, word_count=10, wpm=600)

    assert stretcher.ratios == [pytest.approx(0.5)]
    assert len(pcm_out) == 1000
    assert times_out == [pytest.approx(0.0), pytest.approx(250.0), pytest.approx(500.0)]


def test_time_fit_leaves_audio_alone_when_already_fast_enough():
    stretcher = _ScalingStretcher()
    voice = _bare_piper(stretcher)
    pcm = np.zeros(500, dtype=np.int16)
    times = [0.0, 100.0]
    pcm_out, times_out = voice._time_fit(pcm, times, word_count=10, wpm=600)
    assert stretcher.ratios == []
    assert pcm_out is pcm and times_out is times


def test_time_fit_empty_audio():
    voice = _bare_piper(_ScalingStretcher())
    pcm_out, times_out = voice._time_fit(np.zeros(0, dtype=np.int16), [0.0], 5, 600)
    assert len(pcm_out) == 0
    assert times_out == [0.0]
