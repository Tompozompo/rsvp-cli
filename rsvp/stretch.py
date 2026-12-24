"""Time-stretch PCM via librubberband (ctypes), preserving pitch."""
import ctypes

import numpy as np

_LIBRARY_NAMES = ("librubberband.so.3", "librubberband.so", "librubberband.dylib")
_OPTION_OFFLINE = 1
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
        lib.rubberband_delete.argtypes = [ctypes.c_void_p]
        self._lib = lib

    def stretch(self, pcm: np.ndarray, sample_rate: int, ratio: float) -> np.ndarray:
        if len(pcm) == 0 or ratio <= 0:
            return pcm.astype(np.int16, copy=True)
        if abs(ratio - 1.0) < 1e-6:
            return pcm.astype(np.int16, copy=True)

        samples = np.ascontiguousarray(pcm, dtype=np.float32) / 32768.0
        state = self._lib.rubberband_new(sample_rate, 1, _OPTION_OFFLINE, ratio, 1.0)
        try:
            ptrs = (_FLOAT * 1)(samples.ctypes.data_as(_FLOAT))
            self._lib.rubberband_process(state, ptrs, len(samples), 1)
            return self._drain(state)
        finally:
            self._lib.rubberband_delete(state)

    def _drain(self, state) -> np.ndarray:
        parts = []
        while True:
            available = self._lib.rubberband_available(state)
            if available <= 0:
                break
            buf = np.empty(available, dtype=np.float32)
            ptrs = (_FLOAT * 1)(buf.ctypes.data_as(_FLOAT))
            got = self._lib.rubberband_retrieve(state, ptrs, available)
            parts.append(buf[:got])
        if not parts:
            return np.zeros(0, dtype=np.int16)
        out = np.concatenate(parts) * 32768.0
        return np.clip(out, -32768, 32767).astype(np.int16)
