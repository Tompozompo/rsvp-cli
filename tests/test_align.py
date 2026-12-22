from rsvp.align import align
from rsvp.text import tokenize


def test_direct_hit_positions():
    # espeak reports text_position one byte past the word start
    toks = tokenize("hello world")
    times = align(toks, [(1, 0), (7, 320)])
    assert times == [0.0, 320.0]


def test_unspeaking_marks_are_interpolated():
    # measured in libespeak-ng: "A — dash" -> words at (1,0), (5,159), (10,363)
    toks = tokenize("A — dash")
    times = align(toks, [(1, 0), (5, 159), (10, 363)])
    assert times == [0.0, 79.5, 159.0]


def test_tokens_before_first_event_get_first_time():
    toks = tokenize("--- really")
    times = align(toks, [(5, 0), (12, 400)])
    assert times == [0.0, 0.0]


def test_tokens_after_last_event_get_last_time():
    toks = tokenize("speak ...")
    times = align(toks, [(1, 0), (7, 500)])
    assert times == [0.0, 500.0]


def test_no_events_everything_zero():
    toks = tokenize("a b c")
    assert align(toks, []) == [0.0, 0.0, 0.0]


def test_monotonic_on_tricky_text():
    text = 'Numbers: 123, 3.14, and 1,000 dollars. "Quoted" text—em dash.'
    toks = tokenize(text)
    events = [(1, 0), (10, 405), (11, 834), (11, 1120), (15, 1325), (16, 1465),
              (16, 1665), (16, 1809), (21, 2037), (25, 2171), (26, 2307),
              (31, 2577), (40, 2937), (51, 3356), (54, 3463), (61, 3802)]
    times = align(toks, events)
    assert all(a <= b for a, b in zip(times, times[1:]))
    assert all(t >= 0 for t in times)
