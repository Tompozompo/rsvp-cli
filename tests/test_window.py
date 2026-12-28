from rsvp.window import DISPLAY_DELAY_MS, current_word

TOKENS = [["The", 0.0], ["quick", 45.0], ["brown", 138.0], ["fox.", 262.0]]


def test_current_word_before_start_is_first():
    assert current_word(TOKENS, -5.0) == "The"


def test_current_word_picks_latest_started():
    assert current_word(TOKENS, 45.0) == "quick"
    assert current_word(TOKENS, 137.9) == "quick"
    assert current_word(TOKENS, 138.0) == "brown"


def test_current_word_past_end_sticks_to_last():
    assert current_word(TOKENS, 5000.0) == "fox."


def test_display_delay_is_small_positive():
    assert 0 < DISPLAY_DELAY_MS < 100
