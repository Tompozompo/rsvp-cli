from .lumo import AtspiSource, latest_reply


class LumoWatcher:
    """Polls the Lumo chat transcript and hands each finished reply to `on_reply` once."""

    def __init__(self, on_reply, source=None, interval: float = 0.5):
        self._on_reply = on_reply
        self._source = source or AtspiSource()
        self._interval = interval
        self._last: str | None = None
        self._stop = False

    def poll_once(self) -> str | None:
        entries = self._source.entries()
        reply = latest_reply(entries)
        if reply is None or reply == self._last:
            return None
        self._last = reply
        self._on_reply(reply)
        return reply

    def stop(self) -> None:
        self._stop = True

    def prime(self) -> None:
        self._last = latest_reply(self._source.entries())

    def run(self, forever: bool = True) -> None:
        import time

        self.prime()
        while not self._stop:
            self.poll_once()
            if not forever:
                return
            time.sleep(self._interval)
