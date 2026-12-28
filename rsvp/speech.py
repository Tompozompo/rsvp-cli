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

    def prepare(self, text: str, wpm: int = 300, pause_ms: float = 0.0) -> Utterance:
        tokens = tokenize(text)
        if not tokens:
            return Utterance(np.zeros(0, dtype=np.int16), self.sample_rate, [], [])
        clip = self._voice.synthesize(text, wpm, tokens)
        utt = Utterance(clip.pcm, clip.sample_rate, tokens, list(clip.times_ms))
        return with_pauses(utt, pause_ms) if pause_ms > 0 else utt


def with_pauses(utt: Utterance, pause_ms: float) -> Utterance:
    """Insert silence between words for punctuation, shifting later token times.

    A sentence-ending token gets `pause_ms`, a clause-ending one half that.
    The audio stays the master clock: every later start time moves by the
    inserted samples, so the displayed word still matches the sound.
    """
    sr = utt.sample_rate
    tokens, times, pcm = utt.tokens, utt.times_ms, utt.pcm
    gaps = [0]
    for prev in tokens[:-1]:
        if prev.end_sentence:
            gaps.append(int(sr * pause_ms / 1000.0))
        elif prev.end_clause:
            gaps.append(int(sr * pause_ms / 2000.0))
        else:
            gaps.append(0)
    if not any(gaps):
        return utt
    cuts = [0] + [min(len(pcm), int(t / 1000.0 * sr)) for t in times[1:]] + [len(pcm)]
    parts: list[np.ndarray] = []
    shifted: list[float] = []
    shift = 0
    for i in range(len(times)):
        if gaps[i]:
            parts.append(np.zeros(gaps[i], dtype=np.int16))
            shift += gaps[i]
        shifted.append(times[i] + shift * 1000.0 / sr)
        parts.append(pcm[cuts[i]:cuts[i + 1]])
    return Utterance(np.concatenate(parts), sr, tokens, shifted)
