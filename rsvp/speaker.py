import queue
import threading
import uuid

from .player import Player
from .speech import Speech
from .view import TerminalView
from .voice import make_voice


class Speaker:
    """Queue of texts; a worker thread speaks them one after another."""

    def __init__(self, speech: Speech | None = None, player: Player | None = None,
                 view: TerminalView | None = None, wpm: int = 300, on_event=None):
        self._speech = speech or Speech()
        self._player = player or Player()
        self._view = view or TerminalView()
        self.wpm = wpm
        self._on_event = on_event
        self._queue: queue.Queue[tuple[str, int | None, str | None]] = queue.Queue()
        self._stop = threading.Event()

    def say(self, text: str, wpm: int | None = None, voice: str | None = None) -> None:
        self._queue.put((text, wpm, voice))

    @property
    def voice(self) -> str:
        return self._speech.voice.id

    def set_voice(self, voice_id: str) -> None:
        self._speech.use_voice(make_voice(voice_id))

    def stop(self) -> None:
        self._stop.set()

    def pending(self) -> int:
        return self._queue.qsize()

    def run(self, forever: bool = False) -> None:
        while not self._stop.is_set():
            try:
                text, wpm, voice = self._queue.get(timeout=0.05)
            except queue.Empty:
                if not forever:
                    return
                continue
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

        self._view.begin(utt)
        self._player.play(utt.pcm, utt.sample_rate, self._view.frame, self._stop, on_start=on_start)
        self._view.end()
