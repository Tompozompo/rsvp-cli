import json

from rsvp.config import Settings


def test_load_missing_file_returns_empty(tmp_path):
    assert Settings(tmp_path / "nope.json").load() == {}


def test_load_invalid_json_returns_empty(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("not json")
    assert Settings(path).load() == {}


def test_update_merges_and_persists(tmp_path):
    settings = Settings(tmp_path / "config.json")
    settings.update({"wpm": 500, "voice": "piper:x", "bogus": 1})
    settings.update({"wpm": 600})
    assert json.loads((tmp_path / "config.json").read_text()) == {"wpm": 600, "voice": "piper:x"}


def test_update_ignores_none_values(tmp_path):
    settings = Settings(tmp_path / "config.json")
    settings.update({"wpm": 500, "volume": None})
    assert settings.load() == {"wpm": 500}
