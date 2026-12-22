import sys

from .speech import Utterance

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_CLEAR_LINE = "\r\033[K"


class TerminalView:
    """Shows one word at a fixed pivot column, advancing with the audio clock."""

    def __init__(self, stream=sys.stdout, width: int = 40):
        self._stream = stream
        self._width = width
        self._utf = None
        self._last = -1

    def begin(self, utt: Utterance):
        self._utt = utt
        self._last = -1
        self._write("\n")

    def frame(self, ms: float):
        times = self._utt.times_ms
        idx = self._index_at(ms)
        if idx == self._last:
            return
        self._last = idx
        word = self._utt.tokens[idx].text if 0 <= idx < len(times) else ""
        pct = min(100.0, ms / max(1.0, self._utt.duration_ms) * 100.0)
        bar_width = 20
        filled = int(round(pct / 100.0 * bar_width))
        bar = "#" * filled + "-" * (bar_width - filled)
        self._write(f"{_CLEAR_LINE}{_BOLD}{self._center(word)}{_RESET}  {_DIM}{bar} {pct:3.0f}%{_RESET}")

    def end(self):
        self._write(f"{_CLEAR_LINE}\n")

    def _index_at(self, ms: float) -> int:
        times = self._utt.times_ms
        lo, hi = 0, len(times) - 1
        idx = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if times[mid] <= ms:
                idx = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return idx

    def _center(self, word: str) -> str:
        pivot = max(1, min(len(word) - 1, round(len(word) * 0.32))) if len(word) > 2 else 0
        pad = max(0, self._width // 2 - pivot)
        return " " * pad + word

    def _write(self, text: str):
        self._stream.write(text)
        self._stream.flush()
