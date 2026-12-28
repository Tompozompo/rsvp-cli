import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from rsvp.config import Settings
from rsvp.server import EventHub, make_handler


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.wpm = 300
        self.voice = "espeak:gmw/en-US"
        self.paused = False
        self.cleared = 0
        self.volume = 1.0
        self.pause_ms = 0.0
        self.word = None

    def say(self, text, wpm=None, voice=None):
        self.said.append(text)

    def set_voice(self, voice_id):
        self.voice = voice_id

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def clear(self):
        self.cleared += 1
        self.said.clear()

    def set_volume(self, volume):
        self.volume = max(0.0, min(1.0, volume))

    def seek(self, index=None, direction=None):
        return self.word is not None

    def snapshot(self):
        return {"pending": self.pending(), "wpm": self.wpm, "voice": self.voice,
                "paused": self.paused, "volume": self.volume, "pause_ms": self.pause_ms,
                "word": self.word, "elapsed_ms": 0.0, "duration_ms": 0.0}

    def pending(self):
        return len(self.said)


@pytest.fixture()
def server(tmp_path):
    speaker = FakeSpeaker()
    hub = EventHub()
    settings = Settings(tmp_path / "config.json")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(speaker, hub, settings=settings))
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
    assert result == {"ok": True, "wpm": 420, "voice": voice_id, "volume": 1.0, "pause_ms": 0.0}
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


def test_pause_resume_and_state(server):
    base, speaker, _ = server
    assert _post(base + "/pause", "")["paused"] is True
    assert speaker.paused is True
    state = json.loads(urllib.request.urlopen(base + "/state").read())
    assert state["paused"] is True
    assert _post(base + "/resume", "")["paused"] is False
    assert speaker.paused is False


def test_stop_clears_queue(server):
    base, speaker, _ = server
    _post(base + "/say", "one")
    _post(base + "/say", "two")
    result = _post(base + "/stop", "")
    assert result == {"ok": True, "pending": 0}
    assert speaker.cleared == 1 and speaker.said == []


def test_state_reports_volume_and_word(server):
    base, speaker, _ = server
    speaker.word = "hello"
    _post(base + "/config", json.dumps({"volume": 0.25}))
    state = json.loads(urllib.request.urlopen(base + "/state").read())
    assert state["volume"] == 0.25
    assert state["word"] == "hello"
    assert speaker.volume == 0.25


def test_post_volume_sets_gain(server):
    base, speaker, _ = server
    assert _post(base + "/volume", json.dumps({"volume": 0.2})) == {"ok": True, "volume": 0.2}
    assert speaker.volume == 0.2


def test_post_volume_rejects_out_of_range(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/volume", json.dumps({"volume": 1.5}))
    assert err.value.code == 400


def test_post_seek_next_sentence(server):
    base, speaker, _ = server
    speaker.word = "hello"
    assert _post(base + "/seek", json.dumps({"direction": "next"})) == {"ok": True, "seeking": True}
    speaker.word = None
    assert _post(base + "/seek", json.dumps({"direction": "prev"})) == {"ok": True, "seeking": False}


def test_post_seek_rejects_empty_payload(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/seek", json.dumps({}))
    assert err.value.code == 400


def test_config_persists_across_handler_restart(tmp_path):
    config = tmp_path / "config.json"
    settings = Settings(config)
    speaker = FakeSpeaker()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(speaker, EventHub(), settings=settings))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    _post(base + "/config", json.dumps({"wpm": 700, "volume": 0.3}))
    httpd.shutdown()
    saved = Settings(config).load()
    assert saved["wpm"] == 700 and saved["volume"] == 0.3 and saved["voice"]


def test_post_config_sets_pause_ms(server):
    base, speaker, _ = server
    assert _post(base + "/config", json.dumps({"pause_ms": 250}))["pause_ms"] == 250
    assert speaker.pause_ms == 250
    state = json.loads(urllib.request.urlopen(base + "/state").read())
    assert state["pause_ms"] == 250


def test_post_config_rejects_pause_ms_out_of_range(server):
    base, _, _ = server
    with pytest.raises(urllib.error.HTTPError) as err:
        _post(base + "/config", json.dumps({"pause_ms": 5000}))
    assert err.value.code == 400
