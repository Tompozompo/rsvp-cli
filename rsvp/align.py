from .text import Token


def align(tokens: list[Token], word_events: list[tuple[int, int]]) -> list[float]:
    """Assign each token a start time (ms) from espeak word events.

    espeak reports (byte_position, audio_ms) per spoken word. Byte positions
    point one byte past the word start in this build, so a token matches a
    position inside its span or on the single byte following it.
    """
    times: list[float | None] = [None] * len(tokens)
    cursor = 0
    for pos, ms in word_events:
        while cursor < len(tokens) and tokens[cursor].end < pos:
            cursor += 1
        if cursor >= len(tokens):
            break
        tok = tokens[cursor]
        if tok.start - 1 <= pos <= tok.end:
            if times[cursor] is None:
                times[cursor] = float(ms)

    _fill_gaps(times, word_events)
    return times


def _fill_gaps(times: list[float | None], word_events: list[tuple[int, int]]) -> None:
    known = [i for i, t in enumerate(times) if t is not None]
    if not known:
        for i in range(len(times)):
            times[i] = 0.0
        return

    for i in known:
        times[i] = float(times[i])

    first = known[0]
    for i in range(first):
        times[i] = times[first]
    last = known[-1]
    end_time = word_events[-1][1] if word_events else times[last]
    for i in range(last + 1, len(times)):
        times[i] = float(end_time)

    for a, b in zip(known, known[1:]):
        if b - a <= 1:
            continue
        span = times[b] - times[a]
        for k in range(1, b - a):
            times[a + k] = times[a] + span * k / (b - a)
