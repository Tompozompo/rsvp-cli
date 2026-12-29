import re
from dataclasses import dataclass

_SENTENCE_END = re.compile(r'[.!?…]["\')\]]*$')
_CLAUSE_END = re.compile(r'[,;:—–-]["\')\]]*$')


@dataclass
class Token:
    text: str
    start: int
    end: int
    end_sentence: bool = False
    end_clause: bool = False


def tokenize(text: str) -> list[Token]:
    return [
        Token(text=m.group(), start=m.start(), end=m.end(),
              end_sentence=bool(_SENTENCE_END.search(m.group())),
              end_clause=bool(_CLAUSE_END.search(m.group())))
        for m in re.finditer(r'\S+', text)
    ]


_PIVOT_BY_LENGTH = ((2, 0), (5, 1), (9, 2), (13, 3))


def pivot_index(word: str) -> int:
    """ORP (optimal recognition point) letter index, Spritz length table."""
    for limit, index in _PIVOT_BY_LENGTH:
        if len(word) <= limit:
            return index
    return 4
