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
        self.voice = "espeak:gmw/en-US"

    def say(self, text, wpm=None, voice=None):
        self.said.append(text)

    def set_voice(self, voice_id):
        self.voice = voice_id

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


def test_get_voices_lists_current(server):
    base, speaker, _ = server
    with urllib.request.urlopen(base + "/voices") as resp:
        payload = json.loads(resp.read())
    assert payload["current"] == "espeak:gmw/en-US"
    assert payload["voices"]


def test_post_config_sets_wpm_and_voice(server):
    base, speaker, _ = server
    voice_id = json.loads(urllib.request.urlopen(base + "/voices").read())["voices"][0]["id"]
    result = _post(base + "/config", json.dumps({"wpm": 420, "voice": voice_id}))
    assert result == {"ok": True, "wpm": 420, "voice": voice_id}
    assert speaker.wpm == 420
    with urllib.request.urlopen(base + "/state") as resp:
        state = json.loads(resp.read())
    assert state["wpm"] == 420 and state["voice"] == voice_id


def test_post_config_rejects_bad_wpm(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/config", json.dumps({"wpm": 5}))
    assert err.value.code == 400


def test_post_config_rejects_unknown_voice(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/config", json.dumps({"voice": "nope:x"}))
    assert err.value.code == 400


def test_post_config_rejects_non_json(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/config", "not json")
    assert err.value.code == 400


def test_post_config_accepts_high_wpm_ceiling(server):
    base, speaker, _ = server
    assert _post(base + "/config", json.dumps({"wpm": 900}))["wpm"] == 900
    assert speaker.wpm == 900


def test_post_config_rejects_above_ceiling(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/config", json.dumps({"wpm": 1500}))
    assert err.value.code == 400


def test_voices_endpoint_has_single_espeak_fallback(server):
    base, _, _ = server
    payload = json.loads(urllib.request.urlopen(base + "/voices").read())
    espeak = [v for v in payload["voices"] if v["engine"] == "espeak"]
    assert len(espeak) == 1
