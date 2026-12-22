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
