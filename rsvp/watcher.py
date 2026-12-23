import sys

from .lumo import AtspiSource, latest_reply


class LumoWatcher:
    """Polls the Lumo chat transcript and hands each finished reply to `on_reply` once.

    WebKit's tree flickers: a poll can return the reply, a prefix of it, or nothing.
    The watcher tracks the longest form of the current reply and speaks it once that
    form has stayed unchanged for `settle` seconds.
    """

    def __init__(self, on_reply, source=None, interval: float = 0.5, settle: float = 2.0):
        self._on_reply = on_reply
        self._source = source or AtspiSource()
        self._interval = interval
        self._settle = settle
        self._spoken: str | None = None
        self._candidate: str | None = None
        self._candidate_since = 0.0
        self._stop = False

    def poll_once(self, now: float | None = None) -> str | None:
        import time

        now = time.monotonic() if now is None else now
        entries = self._source.entries()
        reply = latest_reply(entries) if entries else None
        if not reply or reply == self._spoken:
            return None
        self._offer(reply, now)
        if now - self._candidate_since < self._settle:
            return None
        self._spoken = self._candidate
        self._candidate = None
        print(f"watch: speaking {len(self._spoken)} chars", file=sys.stderr, flush=True)
        self._on_reply(self._spoken)
        return self._spoken

    def _offer(self, reply: str, now: float) -> None:
        if self._candidate is not None and self._candidate.startswith(reply):
            return
        self._candidate = reply
        self._candidate_since = now

    def stop(self) -> None:
        self._stop = True

    def run(self, forever: bool = True) -> None:
        import time

        while not self._stop:
            self.poll_once()
            if not forever:
                return
            time.sleep(self._interval)
