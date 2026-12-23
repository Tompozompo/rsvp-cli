from dataclasses import dataclass

import numpy as np

from .text import Token, tokenize
from .voice import Voice, EspeakVoice


@dataclass
class Utterance:
    pcm: np.ndarray
    sample_rate: int
    tokens: list[Token]
    times_ms: list[float]   # start time of each token in the audio

    @property
    def duration_ms(self) -> float:
        return len(self.pcm) / self.sample_rate * 1000.0


class Speech:
    """Turns text into an Utterance using a Voice backend (espeak by default)."""

    def __init__(self, voice: Voice | None = None):
        self._voice = voice or EspeakVoice()

    @property
    def voice(self) -> Voice:
        return self._voice

    @property
    def sample_rate(self) -> int:
        return self._voice.sample_rate

    def use_voice(self, voice: Voice) -> None:
        self._voice = voice

    def prepare(self, text: str, wpm: int = 300) -> Utterance:
        tokens = tokenize(text)
        if not tokens:
            return Utterance(np.zeros(0, dtype=np.int16), self.sample_rate, [], [])
        clip = self._voice.synthesize(text, wpm, tokens)
        return Utterance(clip.pcm, clip.sample_rate, tokens, clip.times_ms)
