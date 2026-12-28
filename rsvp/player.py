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
            audible_offset_ms = position / sample_rate * 1000.0
            remaining_ms = len(pcm) / sample_rate * 1000.0 - audible_offset_ms
            with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
                start = time.monotonic() + float(stream.latency)
                if not started:
                    started = True
                    if on_start:
                        on_start(time.time() + (start - time.monotonic()))
                written = position
                while written < len(pcm) and not stop_event.is_set():
                    if pause is not None and not pause.is_set():
                        break
                    end = min(len(pcm), written + block)
                    piece = _apply_gain(pcm[written:end], None if gain is None else float(gain()))
                    stream.write(piece.reshape(-1, 1))
                    written = end
                    played = audible_offset_ms + max(0.0, (time.monotonic() - start) * 1000.0)
                    on_frame(min(played, audible_offset_ms + remaining_ms))
                if stop_event.is_set():
                    return
                if written >= len(pcm):
                    self._finish(start, remaining_ms, audible_offset_ms, on_frame, stop_event)
                    return
                position = self._audible_sample(start, sample_rate, remaining_ms, audible_offset_ms, block)

    def _wait_until_playing(self, pause, stop_event) -> bool:
        if pause is None:
            return not stop_event.is_set()
        while not pause.wait(0.05):
            if stop_event.is_set():
                return False
        return not stop_event.is_set()

    def _audible_sample(self, start: float, sample_rate: int, remaining_ms: float,
                        audible_offset_ms: float, block: int) -> int:
        played_ms = min(max(0.0, (time.monotonic() - start) * 1000.0), remaining_ms)
        samples = (audible_offset_ms + played_ms) / 1000.0 * sample_rate
        return max(0, (int(samples) // block) * block)

    def _finish(self, start: float, remaining_ms: float, audible_offset_ms: float,
                on_frame, stop_event: threading.Event) -> None:
        while not stop_event.is_set() and time.monotonic() < start + remaining_ms / 1000.0:
            played = audible_offset_ms + max(0.0, (time.monotonic() - start) * 1000.0)
            on_frame(min(played, audible_offset_ms + remaining_ms))
            time.sleep(0.01)
        if not stop_event.is_set():
            on_frame(audible_offset_ms + remaining_ms)


def _apply_gain(piece: np.ndarray, gain: float | None) -> np.ndarray:
    if gain is None or gain == 1.0:
        return piece
    return np.clip(piece.astype(np.float32) * gain, -32768, 32767).astype(np.int16)
