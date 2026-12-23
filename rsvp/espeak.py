import ctypes
import threading
from dataclasses import dataclass

import numpy as np

_WORD = 1
_AUDIO_OUTPUT_RETRIEVAL = 1
_RATE = 1

_LIBRARY_NAMES = ("libespeak-ng.so.1", "libespeak-ng.so", "libespeak-ng.dylib")


class _Event(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("unique_identifier", ctypes.c_uint),
        ("text_position", ctypes.c_int),
        ("length", ctypes.c_int),
        ("audio_position", ctypes.c_int),
        ("sample", ctypes.c_int),
        ("user_data", ctypes.c_void_p),
        ("id", ctypes.c_int),
    ]


_CALLBACK = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.POINTER(_Event)
)


class _Voice(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("languages", ctypes.c_char_p),
        ("identifier", ctypes.c_char_p),
        ("gender", ctypes.c_uint8),
        ("age", ctypes.c_uint8),
        ("variant", ctypes.c_char_p),
        ("name2", ctypes.c_char_p),
        ("score", ctypes.c_int),
    ]


@dataclass
class Synthesis:
    pcm: np.ndarray          # int16 mono
    sample_rate: int
    words: list[tuple[int, int]]  # (byte position in text, ms audio offset)


def _load_library():
    for name in _LIBRARY_NAMES:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    raise RuntimeError("libespeak-ng not found (apt install libespeak-ng1 / brew install espeak-ng)")


class Espeak:
    """libespeak-ng wrapper: text in, PCM + word timestamps out."""

    def __init__(self, voice: str = "en-us"):
        lib = _load_library()
        lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        lib.espeak_Initialize.restype = ctypes.c_int
        lib.espeak_SetParameter.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int]
        lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        lib.espeak_ListVoices.argtypes = [ctypes.c_void_p]
        lib.espeak_ListVoices.restype = ctypes.POINTER(ctypes.POINTER(_Voice))
        lib.espeak_Synth.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p,
        ]
        lib.espeak_Synchronize.argtypes = []
        lib.espeak_SetSynthCallback.argtypes = [_CALLBACK]
        self._lib = lib
        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self._words: list[tuple[int, int]] = []

        sample_rate = lib.espeak_Initialize(_AUDIO_OUTPUT_RETRIEVAL, 0, None, 0)
        if sample_rate <= 0:
            raise RuntimeError("espeak-ng failed to initialize")
        self.sample_rate = sample_rate
        self._cb = _CALLBACK(self._on_audio)
        lib.espeak_SetSynthCallback(self._cb)
        self.set_voice(voice)

    def set_voice(self, voice: str) -> None:
        self._voice = voice
        self._lib.espeak_SetVoiceByName(voice.encode())

    @staticmethod
    def list_voices(prefix: str = "gmw/en") -> list[tuple[str, str]]:
        """(identifier, display name) pairs for espeak voices whose identifier starts with prefix."""
        lib = _load_library()
        lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        lib.espeak_Initialize(1, 0, None, 0)
        lib.espeak_ListVoices.argtypes = [ctypes.c_void_p]
        lib.espeak_ListVoices.restype = ctypes.POINTER(ctypes.POINTER(_Voice))
        voices = lib.espeak_ListVoices(None)
        out = []
        i = 0
        while voices[i]:
            v = voices[i].contents
            ident = v.identifier.decode() if v.identifier else ""
            if ident.startswith(prefix):
                out.append((ident, v.name.decode() if v.name else ident))
            i += 1
        return out

    def _on_audio(self, wav, n_frames, events):
        if n_frames > 0:
            self._chunks.append(ctypes.string_at(wav, n_frames * 2))
        i = 0
        while events[i].type != 0:
            e = events[i]
            if e.type == _WORD:
                self._words.append((e.text_position, e.audio_position))
            i += 1
        return 0

    def synthesize(self, text: str, wpm: int) -> Synthesis:
        data = text.encode("utf-8")
        with self._lock:
            self._chunks.clear()
            self._words.clear()
            self._lib.espeak_SetParameter(_RATE, int(wpm), 0)
            self._lib.espeak_Synth(data, len(data) + 1, 0, 1, 0, 0, None, None)
            self._lib.espeak_Synchronize()
            pcm = np.frombuffer(b"".join(self._chunks), dtype=np.int16).copy()
            words = list(self._words)
        return Synthesis(pcm=pcm, sample_rate=self.sample_rate, words=words)
