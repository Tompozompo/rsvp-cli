import numpy as np
import pytest

from rsvp.speaker import Speaker, sentence_starts
from rsvp.speech import Utterance
from rsvp.text import tokenize


def _utterance(text: str, ms_per_word: int = 100) -> Utterance:
    tokens = tokenize(text)
    times = [float(i * ms_per_word) for i in range(len(tokens))]
    pcm = np.zeros(len(tokens) * ms_per_word * 16, dtype=np.int16)
    return Utterance(pcm, 16000, tokens, times)


class FakeSpeech:
    def __init__(self, text_ms=100):
        self.prepared = []
        self.voice = type("V", (), {"id": "fake:voice"})()
        self._text_ms = text_ms

    def prepare(self, text, wpm=300, pause_ms=0.0):
        self.prepared.append((text, wpm))
        return _utterance(text, self._text_ms)


class ScriptedPlayer:
    """Reports frames from a script; optional callbacks run between frames."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def play(self, pcm, sample_rate, on_frame, stop_event, on_start=None, pause=None, gain=None):
        self.calls.append({"samples": len(pcm), "rate": sample_rate})
        for step in self.script:
            if stop_event.is_set():
                return
            if callable(step):
                step()
            else:
                on_frame(step)


class FakeView:
    def begin(self, utt):
        pass

    def frame(self, ms):
        pass

    def end(self):
        pass


def _speaker(script, text="One two. Three four."):
    speech = FakeSpeech()
    player = ScriptedPlayer(script)
    spk = Speaker(speech=speech, player=player, view=FakeView())
    return spk, speech, player


def test_sentence_starts_are_index_zero_and_starts_after_sentence_end():
    tokens = tokenize("One two. Three four! Five")
    assert sentence_starts(tokens) == [0, 2, 4]


def test_say_plays_and_updates_word_progress():
    spk, speech, player = _speaker([0, 150, 350], "One two. Three four.")
    spk.say("One two. Three four.")
    spk.run(forever=False)
    assert speech.prepared == [("One two. Three four.", 300)]
    assert player.calls and player.calls[0]["samples"] == len(_utterance("One two. Three four.").pcm)
    assert spk.snapshot()["word"] is None  # cleared after finishing


def test_seek_next_sentence_restarts_at_next_sentence_start():
    state = {}

    def jump():
        state["seeking"] = spk.seek(direction="next")

    spk, speech, player = _speaker([0, 150, jump, 350, 450])
    spk.say("One two. Three four.")
    spk.run(forever=False)
    assert state["seeking"] is True
    assert len(player.calls) == 2
    first_len = len(_utterance("One two. Three four.").pcm)
    assert player.calls[0]["samples"] == first_len
    # second pass starts at "Three" (token index 2 => 200 ms into 400 ms audio)
    assert player.calls[1]["samples"] == first_len - 200 * 16


def test_seek_prev_sentence_restarts_current_sentence_when_midway():
    calls = []
    fired = {"done": False}

    def jump():
        if fired["done"]:
            return
        fired["done"] = True
        calls.append(spk.seek(direction="prev"))

    spk, speech, player = _speaker([0, 150, 350, jump], "One two. Three four.")
    spk.say("One two. Three four.")
    spk.run(forever=False)
    # At "four." (token 3, mid sentence 2) prev goes to the start of that sentence: token 2.
    assert calls == [True]
    assert len(player.calls) == 2
    full = len(_utterance("One two. Three four.").pcm)
    assert player.calls[1]["samples"] == full - 200 * 16


def test_seek_prev_at_sentence_start_goes_to_earlier_sentence():
    calls = []
    fired = {"done": False}

    def jump():
        if fired["done"]:
            return
        fired["done"] = True
        calls.append(spk.seek(direction="prev"))

    spk, speech, player = _speaker([0, 150, jump], "One two. Three four.")
    spk.say("One two. Three four.")
    spk.run(forever=False)
    # At 150 ms the current token is "two" (index 1); prev -> sentence start 0.
    assert calls == [True]
    assert len(player.calls) == 2
    assert player.calls[1]["samples"] == len(_utterance("One two. Three four.").pcm)


def test_seek_without_utterance_returns_false():
    spk, _, _ = _speaker([])
    assert spk.seek(direction="next") is False
    assert spk.seek(index=0) is False


def test_wpm_change_mid_utterance_resynthesizes_from_current_word():
    def change():
        spk.wpm = 500

    spk, speech, player = _speaker([0, 150, change, 350, 450, 550])
    spk.say("One two. Three four.")
    spk.run(forever=False)
    assert speech.prepared[0][1] == 300
    assert speech.prepared[1][1] == 500
    # restarts from the current word ("two", index 1 => 100 ms into the audio)
    full = len(_utterance("One two. Three four.").pcm)
    assert player.calls[1]["samples"] == full - 100 * 16


def test_wpm_setter_ignores_same_value():
    spk, _, _ = _speaker([])
    spk.wpm = 300
    assert spk.wpm == 300


def test_seek_landing_during_synthesis_is_honored():
    """A seek that arrives while prepare() runs must not be lost or loop forever."""
    speech = FakeSpeech()
    player = ScriptedPlayer([0, 150, 350, 450])
    spk = Speaker(speech=speech, player=player, view=FakeView())
    original = speech.prepare
    seeks = {"done": False}

    def prepare(text, wpm=300, pause_ms=0.0):
        if len(speech.prepared) >= 1 and not seeks["done"]:
            seeks["done"] = True
            assert spk.seek(direction="next")
        return original(text, wpm, pause_ms)

    speech.prepare = prepare
    spk.say("One two. Three four.")
    player.script = [0, 150, lambda: setattr(spk, "wpm", 400), 350, 450]
    spk.run(forever=False)
    assert seeks["done"]
    assert len(player.calls) == 2
    assert player.calls[1]["samples"] == len(_utterance("One two. Three four.").pcm) - 200 * 16


def test_set_voice_loads_in_background_and_restarts(monkeypatch):
    import threading

    loaded = threading.Event()
    voice = type("V", (), {"id": "fake:other"})()

    def fake_make_voice(voice_id):
        loaded.set()
        return voice

    monkeypatch.setattr("rsvp.speaker.make_voice", fake_make_voice)
    speech = FakeSpeech()
    used = []
    speech.use_voice = used.append
    player = ScriptedPlayer([])
    spk = Speaker(speech=speech, player=player, view=FakeView())
    fired = {"done": False}

    def switch():
        if fired["done"]:
            return
        fired["done"] = True
        spk.set_voice("fake:other")
        loaded.wait(2)

    spk.say("One two. Three four.")
    player.script = [0, 150, switch, 350, 450]
    spk.run(forever=False)
    assert used == [voice]
    assert len(player.calls) == 2
