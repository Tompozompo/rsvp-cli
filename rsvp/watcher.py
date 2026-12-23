from .lumo import AtspiSource, latest_reply


class LumoWatcher:
    """Polls the Lumo chat transcript and hands each finished reply to `on_reply` once.

    A reply counts as finished once it has stayed unchanged for `settle` seconds.
    An unreadable poll (empty transcript) is ignored rather than treated as "no reply".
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
        if not entries:
            return None
        reply = latest_reply(entries)
        if reply == self._spoken:
            return None
        if reply != self._candidate:
            self._candidate = reply
            self._candidate_since = now
            return None
        if reply is None or now - self._candidate_since < self._settle:
            return None
        self._spoken = reply
        self._candidate = None
        self._on_reply(reply)
        return reply

    def stop(self) -> None:
        self._stop = True

    def run(self, forever: bool = True) -> None:
        import time

        while not self._stop:
            self.poll_once()
            if not forever:
                return
            time.sleep(self._interval)
