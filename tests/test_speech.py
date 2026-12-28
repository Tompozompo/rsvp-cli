import numpy as np
import pytest

from rsvp.speech import Speech


@pytest.fixture(scope="module")
def speech():
    return Speech()


def test_prepare_gives_token_per_word_and_matching_times(speech):
    utt = speech.prepare("Hello world. This is a test.", wpm=300)
    assert [t.text for t in utt.tokens] == ["Hello", "world.", "This", "is", "a", "test."]
    assert len(utt.times_ms) == len(utt.tokens)
    assert all(a <= b for a, b in zip(utt.times_ms, utt.times_ms[1:]))


def test_last_token_starts_before_audio_ends(speech):
    utt = speech.prepare("One two three.", wpm=300)
    assert utt.times_ms[-1] < utt.duration_ms
    assert len(utt.pcm) > 0


def test_faster_wpm_shortens_audio(speech):
    slow = speech.prepare("The quick brown fox jumps over the lazy dog.", wpm=200)
    fast = speech.prepare("The quick brown fox jumps over the lazy dog.", wpm=400)
    assert fast.duration_ms < slow.duration_ms


def test_empty_text(speech):
    utt = speech.prepare("   ", wpm=300)
    assert utt.tokens == [] and utt.times_ms == [] and len(utt.pcm) == 0


def test_with_pauses_inserts_silence_and_shifts_later_times():
    from rsvp.speech import Utterance, with_pauses
    from rsvp.text import tokenize

    tokens = tokenize("One two, three. Four five six.")
    times = [0.0, 100.0, 200.0, 300.0, 400.0, 500.0]
    pcm = np.arange(6000, dtype=np.int16)
    out = with_pauses(Utterance(pcm, 1000, tokens, times), pause_ms=400)
    # sentence end after "three." adds 400 ms, clause end after "two," adds 200 ms
    assert len(out.pcm) == len(pcm) + 400 + 200
    assert out.times_ms == [0.0, 100.0, 400.0, 900.0, 1000.0, 1100.0]
    for original, shifted in zip(times, out.times_ms):
        assert out.pcm[int(shifted)] == pcm[int(original)]


def test_with_pauses_zero_returns_same_utterance():
    from rsvp.speech import Utterance, with_pauses
    from rsvp.text import tokenize

    utt = Utterance(np.zeros(100, dtype=np.int16), 1000, tokenize("One. Two."), [0.0, 50.0])
    assert with_pauses(utt, 0) is utt
