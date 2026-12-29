import bisect
import queue
import threading
import time
import uuid

from .player import Player
from .speech import Speech, Utterance
from .view import TerminalView
from .voice import make_voice


def sentence_starts(tokens) -> list[int]:
    return [0] + [i for i in range(1, len(tokens)) if tokens[i - 1].end_sentence]


class Speaker:
    """Queue of texts; a worker thread speaks them one after another.

    `pause` holds the queue and the playhead; `resume` continues where it stopped.
    `stop` aborts the current utterance and drops everything still queued.
    `seek` jumps to a token index or to the next/previous sentence boundary;
    changing wpm or voice mid-utterance re-synthesizes from the current word.
    """

    def __init__(self, speech: Speech | None = None, player: Player | None = None,
                 view: TerminalView | None = None, wpm: int = 300, on_event=None):
        self._speech = speech or Speech()
        self._player = player or Player()
        self._view = view or TerminalView()
        self._wpm = int(wpm)
        self._pause_ms = 0.0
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
        self._utt: Utterance | None = None
        self._token_index = 0
        self._tokens: list[list] | None = None
        self._seek_target: int | None = None
        self._restart = False
        self._voice_seq = 0
        self._loading: str | None = None
        self._playing = False
        self._synthesizing = False

    def say(self, text: str, wpm: int | None = None, voice: str | None = None) -> None:
        self._queue.put((text, wpm, voice))

    @property
    def wpm(self) -> int:
        return self._wpm

    @wpm.setter
    def wpm(self, value: int) -> None:
        value = int(value)
        if value == self._wpm:
            return
        self._wpm = value
        self._request_restart()

    @property
    def pause_ms(self) -> float:
        return self._pause_ms

    @pause_ms.setter
    def pause_ms(self, value: float) -> None:
        self._pause_ms = max(0.0, float(value))

    @property
    def voice(self) -> str:
        return self._speech.voice.id

    def set_voice(self, voice_id: str) -> None:
        """Load a voice in the background, then switch to it and re-synth from the current word."""
        with self._lock:
            self._loading = voice_id
            self._voice_seq += 1
            seq = self._voice_seq
        threading.Thread(target=self._load_voice, args=(voice_id, seq), daemon=True).start()

    def _load_voice(self, voice_id: str, seq: int) -> None:
        voice = None
        try:
            voice = make_voice(voice_id)
        except (ValueError, OSError):
            pass
        with self._lock:
            if seq != self._voice_seq:
                return                      # superseded by a newer pick
            self._loading = None
            if voice is None:
                return
            self._speech.use_voice(voice)
            restart = self._utt is not None
            if restart:
                self._restart = True
        if restart:
            self._abort.set()

    def _request_restart(self) -> None:
        with self._lock:
            if self._utt is None:
                return
            self._restart = True
        self._abort.set()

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
            playing = self._utt is not None
            return {
                "pending": self._queue.qsize(),
                "wpm": self._wpm,
                "voice": self.voice,
                "paused": self.paused,
                "volume": round(self._volume, 3),
                "pause_ms": round(self._pause_ms, 1),
                "loading": self._loading,
                "playing": self._playing,
                "synthesizing": self._synthesizing,
                "word": self._word,
                "index": self._token_index if playing else None,
                "tokens": self._tokens,
                "elapsed_ms": round(self._elapsed_ms, 1),
                "duration_ms": round(self._duration_ms, 1),
                "stamp": round(time.monotonic(), 4),
            }

    def seek(self, index: int | None = None, direction: str | None = None) -> bool:
        """Jump within the current utterance to a token index or next/prev sentence."""
        with self._lock:
            utt = self._utt
            if utt is None:
                return False
            tokens = utt.tokens
            current = self._token_index
            if index is None:
                starts = sentence_starts(tokens)
                if direction == "next":
                    later = [s for s in starts if s > current]
                    target = later[0] if later else len(tokens)
                elif direction == "prev":
                    starts_at = [s for s in starts if s <= current]
                    here = starts_at[-1]
                    target = here if current > here else (starts_at[-2] if len(starts_at) > 1 else 0)
                else:
                    return False
            else:
                target = max(0, min(len(tokens), int(index)))
            if target == current and self._elapsed_ms < 1.0:
                return True
            self._seek_target = target
        self._abort.set()
        return True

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
            self._play(text, self._wpm if wpm is None else wpm, voice)

    def _play(self, text: str, wpm: int, voice: str | None) -> None:
        if voice:
            self._speech.use_voice(make_voice(voice))
        start_index = 0
        while not self._stop.is_set():
            with self._lock:
                self._synthesizing = True
            try:
                utt = self._speech.prepare(text, wpm, self._pause_ms)
            finally:
                with self._lock:
                    self._synthesizing = False
            with self._lock:
                target, restart = self._take_requests()
                index = self._token_index
            if target is None and not restart:
                if not utt.tokens or start_index >= len(utt.tokens):
                    break
                with self._lock:
                    self._utt = utt
                self._play_from(utt, start_index)
                with self._lock:
                    target, restart = self._take_requests()
                    index = self._token_index
            if self._stop.is_set():
                break
            if target is not None:
                if target >= len(utt.tokens):
                    break
                start_index = target
            elif restart:
                start_index = min(index, len(utt.tokens) - 1)
                wpm = self._wpm
            else:
                break
        self._finish_utterance()

    def _take_requests(self) -> tuple[int | None, bool]:
        """Clear and return the pending seek target and restart flag (call under lock)."""
        target, restart = self._seek_target, self._restart
        self._seek_target = None
        self._restart = False
        return target, restart

    def _finish_utterance(self) -> None:
        with self._lock:
            self._utt = None
            self._word = None
            self._elapsed_ms = 0.0
            self._duration_ms = 0.0
            self._tokens = None

    def _play_from(self, utt: Utterance, start_index: int) -> None:
        start_ms = utt.times_ms[start_index]
        start_sample = min(len(utt.pcm), int(start_ms / 1000.0 * utt.sample_rate))
        pcm = utt.pcm[start_sample:]
        tokens = utt.tokens[start_index:]
        times = [max(0.0, t - start_ms) for t in utt.times_ms[start_index:]]
        sub = Utterance(pcm, utt.sample_rate, tokens, times)

        timeline = [[t.text, round(ms, 1)] for t, ms in zip(tokens, times)]
        event = {
            "id": uuid.uuid4().hex[:12],
            "tokens": timeline,
            "duration_ms": round(sub.duration_ms, 1),
            "sample_rate": sub.sample_rate,
            "wpm": self._wpm,
            "voice": self._speech.voice.id,
            "started_at": None,
        }

        def on_start(wall):
            event["started_at"] = round(wall * 1000.0, 1)
            if self._on_event:
                self._on_event(event)

        def on_frame(ms):
            idx = max(0, min(len(tokens) - 1, bisect.bisect_right(times, ms) - 1))
            with self._lock:
                self._token_index = start_index + idx
                self._elapsed_ms = ms
                self._duration_ms = sub.duration_ms
                self._word = tokens[idx].text
            self._view.frame(ms)

        with self._lock:
            self._token_index = start_index
            self._word = tokens[0].text
            self._elapsed_ms = 0.0
            self._duration_ms = sub.duration_ms
            self._tokens = timeline
        self._abort.clear()
        self._view.begin(sub)
        with self._lock:
            self._playing = True
        try:
            self._player.play(sub.pcm, sub.sample_rate, on_frame, self._abort,
                              on_start=on_start, pause=self._pause, gain=lambda: self._volume)
        finally:
            with self._lock:
                self._playing = False
            self._view.end()
