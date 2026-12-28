"""Time-stretch PCM via librubberband (ctypes), preserving pitch.

Uses the offline, finer-engine, formant-preserving configuration: the default
"faster" engine and realtime mode do not compress far (they stop near 0.7x).
Rubberband's achieved ratio drifts a few percent from the requested one, so a
second pass corrects the length to the requested ratio.
"""
import ctypes

import numpy as np

_LIBRARY_NAMES = ("librubberband.so.3", "librubberband.so", "librubberband.dylib")
_OPTIONS = 0x20000000 | 0x01000000 | 0x00000200
_BLOCK = 4096
_FLOAT = ctypes.POINTER(ctypes.c_float)
_FLOAT_PTRS = ctypes.POINTER(_FLOAT)


def _load_library():
    for name in _LIBRARY_NAMES:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    raise RuntimeError("librubberband not found (apt install librubberband3 / brew install rubberband)")


class TimeStretch:
    """Stretches mono int16 PCM so its length becomes `ratio` times the original."""

    def __init__(self):
        lib = _load_library()
        lib.rubberband_new.restype = ctypes.c_void_p
        lib.rubberband_new.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_int,
                                       ctypes.c_double, ctypes.c_double]
        lib.rubberband_process.argtypes = [ctypes.c_void_p, _FLOAT_PTRS, ctypes.c_uint, ctypes.c_int]
        lib.rubberband_available.argtypes = [ctypes.c_void_p]
        lib.rubberband_available.restype = ctypes.c_int
        lib.rubberband_retrieve.argtypes = [ctypes.c_void_p, _FLOAT_PTRS, ctypes.c_uint]
        lib.rubberband_retrieve.restype = ctypes.c_uint
        lib.rubberband_set_max_process_size.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        lib.rubberband_delete.argtypes = [ctypes.c_void_p]
        self._lib = lib

    def stretch(self, pcm: np.ndarray, sample_rate: int, ratio: float) -> np.ndarray:
        if len(pcm) == 0 or ratio <= 0:
            return pcm.astype(np.int16, copy=True)
        if abs(ratio - 1.0) < 1e-6:
            return pcm.astype(np.int16, copy=True)

        samples = np.ascontiguousarray(pcm, dtype=np.float32) / 32768.0
        out = self._run(samples, sample_rate, ratio)
        target = int(len(samples) * ratio)
        if target > 0 and abs(len(out) - target) > 0.005 * target:
            out = self._run(samples, sample_rate, ratio * target / len(out))
        return np.clip(out * 32768.0, -32768, 32767).astype(np.int16)

    def _run(self, samples: np.ndarray, sample_rate: int, ratio: float) -> np.ndarray:
        state = self._lib.rubberband_new(sample_rate, 1, _OPTIONS, ratio, 1.0)
        self._lib.rubberband_set_max_process_size(state, _BLOCK)
        try:
            parts = []
            pos = 0
            total = len(samples)
            while pos < total:
                take = min(_BLOCK, total - pos)
                chunk = np.ascontiguousarray(samples[pos:pos + take], dtype=np.float32)
                ptrs = (_FLOAT * 1)(chunk.ctypes.data_as(_FLOAT))
                self._lib.rubberband_process(state, ptrs, take, 1 if pos + take >= total else 0)
                pos += take
                parts.extend(self._drain(state))
            return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        finally:
            self._lib.rubberband_delete(state)

    def _drain(self, state) -> list[np.ndarray]:
        parts = []
        while True:
            available = self._lib.rubberband_available(state)
            if available <= 0:
                break
            buf = np.empty(available, dtype=np.float32)
            ptrs = (_FLOAT * 1)(buf.ctypes.data_as(_FLOAT))
            got = self._lib.rubberband_retrieve(state, ptrs, available)
            parts.append(buf[:got])
        return parts
