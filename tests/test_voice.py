from pathlib import Path
from unittest import mock

import numpy as np
import pytest

from rsvp.text import tokenize
from rsvp.voice import PiperVoice, _fit, _piper_label, _piper_sort_key, available_voices


def test_piper_label_formats_dashes():
    assert _piper_label("en_US-lessac-high") == "en_US · lessac · high"


def test_available_voices_lists_piper_quality_order(tmp_path):
    for stem in ("en_US-amy-medium", "en_GB-cori-high", "en_US-ryan-low"):
        (tmp_path / f"{stem}.onnx").write_bytes(b"")
    ids = [v["id"] for v in available_voices(tmp_path)]
    assert ids[:3] == ["piper:en_GB-cori-high", "piper:en_US-amy-medium", "piper:en_US-ryan-low"]


def test_available_voices_single_espeak_fallback(tmp_path):
    voices = available_voices(tmp_path)
    espeak = [v for v in voices if v["engine"] == "espeak"]
    assert len(espeak) == 1
    assert espeak[0]["id"] == "espeak:gmw/en-US"


def test_piper_sort_key_ranks_quality():
    keys = [_piper_sort_key(Path(n)) for n in ("a-low", "b-high", "c-medium")]
    assert sorted(keys) == [_piper_sort_key(Path("b-high")),
                            _piper_sort_key(Path("c-medium")),
                            _piper_sort_key(Path("a-low"))]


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
