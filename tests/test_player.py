import numpy as np

from rsvp.player import _apply_gain


def test_apply_gain_scales_samples():
    piece = np.array([1000, -1000, 32767], dtype=np.int16)
    assert list(_apply_gain(piece, 0.5)) == [500, -500, 16383]


def test_apply_gain_clips_at_int16_bounds():
    piece = np.array([30000, -30000], dtype=np.int16)
    assert list(_apply_gain(piece, 2.0)) == [32767, -32768]


def test_apply_gain_unit_and_none_are_identity():
    piece = np.array([123, -456], dtype=np.int16)
    assert _apply_gain(piece, None) is piece
    assert _apply_gain(piece, 1.0) is piece


def test_apply_gain_zero_is_silence():
    piece = np.array([1234, -4321], dtype=np.int16)
    assert list(_apply_gain(piece, 0.0)) == [0, 0]
