from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .espeak import Espeak
from .stretch import TimeStretch
from .text import Token

VOICES_DIR = Path.home() / ".local" / "share" / "rsvp" / "voices"
_PIPER_LENGTH_EXPONENT = 1.586
_PIPER_MIN_LENGTH_SCALE = 0.3
_CALIBRATION_TEXT = "The quick brown fox jumps over the lazy dog while the reader waits."
_FALLBACK_ESPEAK = ("gmw/en-US", "espeak")
# Curated shortlist, best first: (model stem, short label).
_CURATED_VOICES = (
    ("en_GB-cori-high", "cori (GB)"),
    ("en_US-lessac-high", "lessac (US)"),
    ("en_US-ryan-high", "ryan (US)"),
    ("en_GB-alan-medium", "alan (GB)"),
)


@dataclass
class Clip:
    pcm: np.ndarray
    sample_rate: int
    times_ms: list[float]


class Voice:
    """A text-to-speech backend that returns PCM plus a start time per token."""

    id: str
    label: str
    sample_rate: int

    def synthesize(self, text: str, wpm: int, tokens: list[Token]) -> Clip:
        raise NotImplementedError


class EspeakVoice(Voice):
    engine = "espeak"

    def __init__(self, identifier: str = "gmw/en-US", label: str | None = None):
        self._espeak = Espeak(identifier)
        self.id = f"espeak:{identifier}"
        self.label = label or identifier
        self.sample_rate = self._espeak.sample_rate

    def synthesize(self, text: str, wpm: int, tokens: list[Token]) -> Clip:
        from .align import align

        synth = self._espeak.synthesize(text, wpm)
        return Clip(synth.pcm, synth.sample_rate, align(tokens, synth.words))


class PiperVoice(Voice):
    engine = "piper"

    def __init__(self, model_path: Path, stretcher: TimeStretch | None = None):
        from piper import PiperVoice as _PiperVoice

        self._model = _PiperVoice.load(model_path, include_alignments=True)
        self._name = model_path.stem
        self.id = f"piper:{self._name}"
        self.label = _piper_label(self._name)
        self.sample_rate = self._model.config.sample_rate
        self._stretcher = stretcher or TimeStretch()
        self._natural_wpm = self._calibrate()

    def _calibrate(self) -> float:
        from piper import SynthesisConfig

        chunks = list(self._model.synthesize(_CALIBRATION_TEXT, syn_config=SynthesisConfig(length_scale=1.0)))
        seconds = sum(len(c.audio_int16_array) for c in chunks) / self.sample_rate
        return len(_CALIBRATION_TEXT.split()) / seconds * 60.0

    def _length_scale(self, wpm: int) -> float:
        return (self._natural_wpm / max(60, wpm)) ** _PIPER_LENGTH_EXPONENT

    def synthesize(self, text: str, wpm: int, tokens: list[Token]) -> Clip:
        from piper import SynthesisConfig

        scale = max(_PIPER_MIN_LENGTH_SCALE, self._length_scale(wpm))
        chunks = list(self._model.synthesize(text, syn_config=SynthesisConfig(length_scale=scale),
                                              include_alignments=True))
        parts = [c.audio_int16_array for c in chunks]
        pcm = np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)
        times = _fit(self._word_times(chunks), len(tokens))
        pcm, times = self._time_fit(pcm, times, len(tokens), wpm)
        return Clip(pcm, self.sample_rate, times)

    def _time_fit(self, pcm: np.ndarray, times: list[float], word_count: int, wpm: int):
        """Piper's length_scale saturates near 0.3; stretch the PCM to hit wpm above that."""
        target_s = word_count / wpm * 60.0
        actual_s = len(pcm) / self.sample_rate
        if actual_s <= 0 or actual_s <= target_s * 1.02:
            return pcm, times
        ratio = target_s / actual_s
        stretched = self._stretcher.stretch(pcm, self.sample_rate, ratio)
        return stretched, [t * ratio for t in times]

    def _word_times(self, chunks) -> list[float]:
        times: list[float] = []
        offset = 0
        for chunk in chunks:
            alignments = chunk.phoneme_alignments
            if not alignments:
                offset += len(chunk.audio_int16_array)
                continue
            cursor = 0
            at_word_start = True
            for entry in alignments:
                phoneme = entry.phoneme
                if phoneme in ("^", "$"):
                    cursor += entry.num_samples
                    continue
                if phoneme == " ":
                    at_word_start = True
                elif at_word_start:
                    times.append((offset + cursor) / self.sample_rate * 1000.0)
                    at_word_start = False
                cursor += entry.num_samples
            offset += len(chunk.audio_int16_array)
        return times


def _fit(word_times: list[float], count: int) -> list[float]:
    """Stretch or shrink an anchor list onto `count` tokens, keeping it monotonic."""
    if count == 0:
        return []
    if not word_times:
        return [0.0] * count
    if len(word_times) == count:
        return list(word_times)
    last = len(word_times) - 1
    return [word_times[round(i * last / max(1, count - 1))] for i in range(count)]


def _piper_label(stem: str) -> str:
    """Short label for a model stem; curated voices use their short name."""
    for known, label in _CURATED_VOICES:
        if stem == known:
            return label
    return " · ".join(stem.split("-"))


def available_voices(piper_dir: Path = VOICES_DIR) -> list[dict]:
    """Curated piper shortlist (only models present on disk) plus the espeak fallback."""
    voices = []
    for stem, label in _CURATED_VOICES:
        if (piper_dir / f"{stem}.onnx").is_file():
            voices.append({"id": f"piper:{stem}", "label": label, "engine": "piper"})
    identifier, label = _FALLBACK_ESPEAK
    voices.append({"id": f"espeak:{identifier}", "label": label, "engine": "espeak"})
    return voices


def make_voice(voice_id: str, piper_dir: Path = VOICES_DIR) -> Voice:
    engine, _, name = voice_id.partition(":")
    if engine == "piper":
        return PiperVoice(piper_dir / f"{name}.onnx")
    if engine == "espeak":
        return EspeakVoice(name)
    raise ValueError(f"unknown voice: {voice_id}")
