import threading
import time

import numpy as np
import sounddevice as sd


class Player:
    """Streams PCM to the sound device and reports the audio-clock playhead.

    The playhead is the number of milliseconds currently reaching the DAC, so
    anything indexed by it (word display, progress) is in sync with the sound.
    """

    def __init__(self, block_ms: float = 25.0):
        self._block_ms = block_ms

    def play(self, pcm: np.ndarray, sample_rate: int, on_frame, stop_event: threading.Event,
             on_start=None):
        """Block until the buffer has played; on_frame(ms_played) is called repeatedly.

        on_start(epoch_seconds) fires when the first sample reaches the DAC.
        """
        pcm = np.ascontiguousarray(pcm, dtype=np.int16)
        total_ms = len(pcm) / sample_rate * 1000.0
        if len(pcm) == 0:
            on_frame(total_ms)
            return

        block = max(1, int(sample_rate * self._block_ms / 1000.0))
        with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16") as stream:
            start = time.monotonic() + float(stream.latency)
            if on_start:
                on_start(time.time() + (start - time.monotonic()))
            written = 0
            while written < len(pcm) and not stop_event.is_set():
                end = min(len(pcm), written + block)
                stream.write(pcm[written:end].reshape(-1, 1))
                written = end
                on_frame(max(0.0, min((time.monotonic() - start) * 1000.0, total_ms)))
            while not stop_event.is_set() and time.monotonic() < start + total_ms / 1000.0:
                on_frame(max(0.0, min((time.monotonic() - start) * 1000.0, total_ms)))
                time.sleep(0.01)
            if not stop_event.is_set():
                on_frame(total_ms)
