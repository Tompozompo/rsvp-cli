from rsvp.text import pivot_index, tokenize


def test_splits_on_whitespace():
    toks = tokenize("hello  world\n\nnew line")
    assert [t.text for t in toks] == ["hello", "world", "new", "line"]


def test_offsets_point_into_source():
    text = "one two. three"
    for t in tokenize(text):
        assert text[t.start:t.end] == t.text


def test_sentence_and_clause_flags():
    toks = tokenize('End. "Quoted!" mid, tail; done:')
    assert toks[0].end_sentence
    assert toks[1].end_sentence
    assert toks[2].end_clause
    assert toks[3].end_clause
    assert toks[4].end_clause


def test_plain_word_has_no_flags():
    (tok,) = tokenize("word")
    assert not (tok.end_sentence or tok.end_clause)


def test_empty_text():
    assert tokenize("") == []
    assert tokenize("   \n ") == []


def test_pivot_index_uses_spritz_length_table():
    assert [pivot_index(w) for w in ("a", "of", "the", "word", "five!", "sixsix", "ninechars",
                                     "thirteenchars", "fourteencharsx")] == [0, 0, 1, 1, 1, 2, 2, 3, 4]
