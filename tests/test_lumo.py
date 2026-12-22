from rsvp.lumo import Entry, latest_reply
from rsvp.watcher import LumoWatcher


def entries(*pairs):
    return [Entry(role, text) for role, text in pairs]


def test_latest_reply_is_the_text_after_the_last_user_message():
    e = entries(
        ("paragraph", "old answer"),
        ("user", "question"),
        ("paragraph", "part one"),
        ("list_item", "item"),
        ("paragraph", "part two"),
    )
    assert latest_reply(e) == "part one\nitem\npart two"


def test_latest_reply_is_none_while_generating():
    e = entries(("user", "q"), ("paragraph", "partial"), ("stop", ""))
    assert latest_reply(e) is None


def test_latest_reply_is_none_without_an_answer():
    assert latest_reply(entries(("user", "q"))) is None


class FakeSource:
    def __init__(self, *batches):
        self._batches = list(batches)
        self._last = self._batches[-1] if self._batches else []

    def entries(self):
        if len(self._batches) > 1:
            return self._batches.pop(0)
        return self._batches[0]


def test_watcher_says_each_reply_once():
    said = []
    first = entries(("user", "q"), ("paragraph", "one"))
    second = entries(("user", "q"), ("paragraph", "two"))
    source = FakeSource(first, first, second)
    w = LumoWatcher(said.append, source=source)
    w.poll_once()
    w.poll_once()
    w.poll_once()
    assert said == ["one", "two"]


def test_watcher_skips_partial_replies():
    said = []
    source = FakeSource(entries(("user", "q"), ("paragraph", "x"), ("stop", "")))
    LumoWatcher(said.append, source=source).poll_once()
    assert said == []
