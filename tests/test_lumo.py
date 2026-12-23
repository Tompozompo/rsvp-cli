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


def test_latest_reply_ignores_the_stop_marker():
    e = entries(("user", "q"), ("paragraph", "partial"), ("stop", ""))
    assert latest_reply(e) == "partial"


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


def test_watcher_speaks_a_reply_once_it_settles():
    said = []
    final = entries(("user", "q"), ("paragraph", "one"))
    w = LumoWatcher(said.append, source=FakeSource(final), settle=2.0)
    assert w.poll_once(now=0.0) is None
    assert w.poll_once(now=1.0) is None
    assert w.poll_once(now=2.5) == "one"
    assert w.poll_once(now=4.0) is None
    assert said == ["one"]


def test_watcher_skips_a_reply_that_changes_then_settles():
    said = []
    partial = entries(("user", "q"), ("paragraph", "x"))
    final = entries(("user", "q"), ("paragraph", "xy"))
    w = LumoWatcher(said.append, source=FakeSource(partial, final), settle=1.0)
    assert w.poll_once(now=0.0) is None
    assert w.poll_once(now=0.5) is None
    assert w.poll_once(now=2.0) == "xy"
    assert said == ["xy"]


def test_watcher_ignores_an_unreadable_poll():
    said = []
    source = FakeSource([], [], entries(("user", "q"), ("paragraph", "one")))
    w = LumoWatcher(said.append, source=source, settle=1.0)
    assert w.poll_once(now=0.0) is None
    assert w.poll_once(now=1.0) is None
    assert w.poll_once(now=2.0) is None
    assert w.poll_once(now=4.0) == "one"
    assert said == ["one"]


def test_watcher_speaks_a_new_reply_after_the_first():
    said = []
    one = entries(("user", "q"), ("paragraph", "one"))
    two = entries(("user", "q"), ("paragraph", "one"), ("user", "q2"), ("paragraph", "two"))
    w = LumoWatcher(said.append, source=FakeSource(one, one, two, two), settle=1.0)
    w.poll_once(now=0.0)
    w.poll_once(now=2.0)
    w.poll_once(now=3.0)
    w.poll_once(now=5.0)
    assert said == ["one", "two"]
