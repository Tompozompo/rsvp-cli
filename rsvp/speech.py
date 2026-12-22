from dataclasses import dataclass

import numpy as np

from .align import align
from .espeak import Espeak
from .text import Token, tokenize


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
    def __init__(self):
        self._espeak = Espeak()

    def prepare(self, text: str, wpm: int = 300) -> Utterance:
        tokens = tokenize(text)
        if not tokens:
            return Utterance(np.zeros(0, dtype=np.int16), self._espeak.sample_rate, [], [])
        synth = self._espeak.synthesize(text, wpm)
        return Utterance(synth.pcm, synth.sample_rate, tokens, align(tokens, synth.words))
