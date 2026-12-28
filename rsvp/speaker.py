import bisect
import queue
import threading
import uuid

from .player import Player
from .speech import Speech
from .view import TerminalView
from .voice import make_voice


class Speaker:
    """Queue of texts; a worker thread speaks them one after another.

    `pause` holds the queue and the playhead; `resume` continues where it stopped.
    `stop` aborts the current utterance and drops everything still queued.
    """

    def __init__(self, speech: Speech | None = None, player: Player | None = None,
                 view: TerminalView | None = None, wpm: int = 300, on_event=None):
        self._speech = speech or Speech()
        self._player = player or Player()
        self._view = view or TerminalView()
        self.wpm = wpm
        self._on_event = on_event
        self._queue: queue.Queue[tuple[str, int | None, str | None]] = queue.Queue()
        self._stop = threading.Event()
        self._abort = threading.Event()
        self._pause = threading.Event()
        self._pause.set()
        self._volume = 1.0
        self._lock = threading.Lock()
        self._word: str | None = None
        self._elapsed_ms = 0.0
        self._duration_ms = 0.0

    def say(self, text: str, wpm: int | None = None, voice: str | None = None) -> None:
        self._queue.put((text, wpm, voice))

    @property
    def voice(self) -> str:
        return self._speech.voice.id

    def set_voice(self, voice_id: str) -> None:
        self._speech.use_voice(make_voice(voice_id))

    def stop(self) -> None:
        self._stop.set()
        self._abort.set()
        self._clear_queue()

    def clear(self) -> None:
        """Abort the current utterance and drop the queue, keeping the worker alive."""
        self._abort.set()
        self._clear_queue()

    def pause(self) -> None:
        self._pause.clear()

    def resume(self) -> None:
        self._pause.set()

    @property
    def paused(self) -> bool:
        return not self._pause.is_set()

    @property
    def volume(self) -> float:
        return self._volume

    def set_volume(self, volume: float) -> None:
        self._volume = max(0.0, min(1.0, float(volume)))

    def pending(self) -> int:
        return self._queue.qsize()

    def snapshot(self) -> dict:
        """What is being spoken right now, plus the queue and config."""
        with self._lock:
            return {
                "pending": self._queue.qsize(),
                "wpm": self.wpm,
                "voice": self.voice,
                "paused": self.paused,
                "volume": round(self._volume, 3),
                "word": self._word,
                "elapsed_ms": round(self._elapsed_ms, 1),
                "duration_ms": round(self._duration_ms, 1),
            }

    def _clear_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def run(self, forever: bool = False) -> None:
        while not self._stop.is_set():
            try:
                text, wpm, voice = self._queue.get(timeout=0.05)
            except queue.Empty:
                if not forever:
                    return
                continue
            self._abort.clear()
            self._play(text, self.wpm if wpm is None else wpm, voice)

    def _play(self, text: str, wpm: int, voice: str | None) -> None:
        if voice:
            self._speech.use_voice(make_voice(voice))
        utt = self._speech.prepare(text, wpm)
        if not utt.tokens:
            return
        event = {
            "id": uuid.uuid4().hex[:12],
            "tokens": [[t.text, round(ms, 1)] for t, ms in zip(utt.tokens, utt.times_ms)],
            "duration_ms": round(utt.duration_ms, 1),
            "sample_rate": utt.sample_rate,
            "wpm": wpm,
            "voice": self._speech.voice.id,
            "started_at": None,
        }

        def on_start(wall):
            event["started_at"] = round(wall * 1000.0, 1)
            if self._on_event:
                self._on_event(event)

        def on_frame(ms):
            idx = max(0, bisect.bisect_right(utt.times_ms, ms) - 1)
            with self._lock:
                self._elapsed_ms = ms
                self._duration_ms = utt.duration_ms
                self._word = utt.tokens[idx].text if idx < len(utt.tokens) else None
            self._view.frame(ms)

        with self._lock:
            self._word = utt.tokens[0].text
            self._elapsed_ms = 0.0
            self._duration_ms = utt.duration_ms
        self._view.begin(utt)
        try:
            self._player.play(utt.pcm, utt.sample_rate, on_frame, self._abort,
                              on_start=on_start, pause=self._pause, gain=lambda: self._volume)
        finally:
            with self._lock:
                self._word = None
                self._elapsed_ms = 0.0
                self._duration_ms = 0.0
            self._view.end()
