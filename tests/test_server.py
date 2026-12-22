import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from rsvp.server import EventHub, make_handler


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.wpm = 300

    def say(self, text):
        self.said.append(text)

    def pending(self):
        return len(self.said)


@pytest.fixture()
def server():
    speaker = FakeSpeaker()
    hub = EventHub()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(speaker, hub))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", speaker, hub
    httpd.shutdown()


def _post(url, body, headers=None):
    req = urllib.request.Request(url, data=body.encode(), method="POST",
                                 headers=headers or {})
    with urllib.request.urlopen(req) as resp:
        return json.loads(resp.read())


def test_post_say_queues_text(server):
    base, speaker, _ = server
    assert _post(base + "/say", "hello there") == {"ok": True, "pending": 1}
    assert speaker.said == ["hello there"]


def test_post_say_rejects_empty(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/say", "   ")
    assert err.value.code == 400


def test_get_reports_state(server):
    base, _, _ = server
    with urllib.request.urlopen(base + "/") as resp:
        assert json.loads(resp.read())["wpm"] == 300


def test_cors_allows_site_origin(server):
    base, _, _ = server
    req = urllib.request.Request(base + "/say", data=b"hi", method="POST",
                                 headers={"Origin": "https://tompamon.com"})
    with urllib.request.urlopen(req) as resp:
        assert resp.headers["Access-Control-Allow-Origin"] == "https://tompamon.com"


def test_options_preflight(server):
    base, _, _ = server
    req = urllib.request.Request(base + "/say", method="OPTIONS",
                                 headers={"Origin": "https://tompamon.com"})
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 204
        assert "Access-Control-Allow-Methods" in resp.headers


def test_event_hub_fanout():
    hub = EventHub()
    a, b = hub.subscribe(), hub.subscribe()
    hub.publish({"id": "x"})
    assert a.get_nowait() == {"id": "x"}
    assert b.get_nowait() == {"id": "x"}
