import threading
import time

import numpy as np
import sounddevice as sd


class Player:
    """Streams PCM to the sound device and reports the audio-clock playhead.

    The playhead is the number of milliseconds currently reaching the DAC, so
    anything indexed by it (word display, progress) is in sync with the sound.

    `pause` is a threading.Event that is set while playing; clearing it suspends
    output and preserves the playhead, setting it again resumes from there.
    """

    def __init__(self, block_ms: float = 25.0):
        self._block_ms = block_ms

    def play(self, pcm: np.ndarray, sample_rate: int, on_frame, stop_event: threading.Event,
             on_start=None, pause: threading.Event | None = None, gain=None):
        """Block until the buffer has played; on_frame(ms_played) is called repeatedly.

        on_start(epoch_seconds) fires when the first sample reaches the DAC.
        `gain` is an optional callable returning the output gain (1.0 = unchanged),
        sampled per block so volume changes apply mid-utterance.
        """
        pcm = np.ascontiguousarray(pcm, dtype=np.int16)
        if len(pcm) == 0:
            on_frame(0.0)
            return

        block = max(1, int(sample_rate * self._block_ms / 1000.0))
        position = 0
        started = False
        while position < len(pcm) and not stop_event.is_set():
            if not self._wait_until_playing(pause, stop_event):
                return
            position = self._run(pcm, sample_rate, block, position, gain, pause, stop_event,
                                 on_frame, on_start if not started else None)
            started = True

    def _run(self, pcm, sample_rate, block, position, gain, pause, stop_event, on_frame, on_start):
        """Play from `position` until the buffer ends, pause clears, or stop fires.

        Returns the sample position to resume from.
        """
        offset_ms = position / sample_rate * 1000.0
        total_ms = len(pcm) / sample_rate * 1000.0
        with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
            start = time.monotonic() + float(stream.latency)
            if on_start:
                on_start(time.time() + float(stream.latency))
            written = position
            while written < len(pcm) and not stop_event.is_set():
                if pause is not None and not pause.is_set():
                    break
                end = min(len(pcm), written + block)
                piece = _apply_gain(pcm[written:end], None if gain is None else float(gain()))
                stream.write(piece.reshape(-1, 1))
                written = end
                on_frame(min(offset_ms + _elapsed(start) * 1000.0, total_ms))
            if stop_event.is_set():
                return written
            if written >= len(pcm):
                self._finish(start, offset_ms, total_ms, on_frame, stop_event)
                return written
            samples = (offset_ms + _elapsed(start) * 1000.0) / 1000.0 * sample_rate
            return max(0, (int(samples) // block) * block)

    @staticmethod
    def _finish(start: float, offset_ms: float, total_ms: float, on_frame, stop_event):
        while not stop_event.is_set() and time.monotonic() < start + (total_ms - offset_ms) / 1000.0:
            on_frame(min(offset_ms + _elapsed(start) * 1000.0, total_ms))
            time.sleep(0.01)
        if not stop_event.is_set():
            on_frame(total_ms)

    @staticmethod
    def _wait_until_playing(pause, stop_event) -> bool:
        if pause is None:
            return not stop_event.is_set()
        while not pause.wait(0.05):
            if stop_event.is_set():
                return False
        return not stop_event.is_set()


def _elapsed(start: float) -> float:
    return max(0.0, time.monotonic() - start)


def _apply_gain(piece: np.ndarray, gain: float | None) -> np.ndarray:
    if gain is None or gain == 1.0:
        return piece
    return np.clip(piece.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
