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
