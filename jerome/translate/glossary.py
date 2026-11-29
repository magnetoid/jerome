"""Glossary matching: does a term occur in a text? Pure functions, no database.

A term matches at a word start and may carry up to three more letters (an inflection:
"Warden" finds "Wardens", "Hüter" finds "Hütern"), but not a longer word ("Wardenship").
Words of a term are separated by any whitespace. On the source side an uppercase letter in
the term makes the match case-sensitive; on the target side it never is.

On the target side a word before the last that ends in e, em, en, er or es may take another
of these endings or none, as a German adjective does ("dunkles Haus" finds "dunklen Haus",
"Grauer Orden" finds "Grauen Ordens"); at least three letters stay. The last word keeps the
rule above, so "Roderich" never finds "Roderick". The source side keeps the stricter rule, since it
decides which paragraphs are checked.

Term and text are compared folded (``_fold``): Unicode NFC, and a typographic apostrophe
(’ ʼ ‘) read as a straight one. Only the comparison is folded; no stored or returned text is.
"""

import re
import unicodedata
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import accumulate
from typing import Literal

from jerome.documents.model import PLACEHOLDER

Side = Literal["source", "target"]

__all__ = [
    "GlossaryEntry",
    "LoweredTexts",
    "ProposedTerm",
    "matching_blocks",
    "normalise",
    "occurs",
    "plain",
    "spans",
]


@dataclass(frozen=True)
class GlossaryEntry:
    source: str
    target: str
    note: str | None = None


@dataclass(frozen=True)
class ProposedTerm:
    source: str
    target: str
    kind: str
    note: str | None


def normalise(text: str) -> str:
    """Trim the text and collapse every run of whitespace to one space."""
    return " ".join(text.split())


def plain(text: str) -> str:
    """The text as a reader sees it: without placeholders."""
    return text.replace(PLACEHOLDER, "")


_APOSTROPHES = str.maketrans({"\u2019": "'", "\u02bc": "'", "\u2018": "'"})


def _fold(text: str) -> str:
    """The form term and text are compared in: NFC, with straight apostrophes."""
    return unicodedata.normalize("NFC", text).translate(_APOSTROPHES)


_ENDINGS = ("em", "en", "er", "es", "e")  # longest first
_ANY_ENDING = "(?:em|en|er|es|e)?"


def _leading_target_word(word: str) -> str:
    """A target word before the last: its ending, if it has one, may be any other."""
    for ending in _ENDINGS:
        stem = word[: -len(ending)]
        if word.lower().endswith(ending) and len(stem) >= 3:
            return re.escape(stem) + _ANY_ENDING
    return re.escape(word)


@lru_cache(maxsize=2048)
def _pattern(term: str, side: Side) -> re.Pattern[str]:
    *leading, last = term.split()
    if side == "target":
        leading = [_leading_target_word(w) for w in leading]
    else:
        leading = [re.escape(w) for w in leading]
    words = r"\s+".join([*leading, re.escape(last)]) + r"\w{0,3}"
    flags = re.IGNORECASE if side == "target" or term == term.lower() else 0
    return re.compile(rf"(?<!\w){words}(?!\w)", flags)


def spans(term: str, text: str, *, side: Side) -> list[tuple[int, int]]:
    """Where the term matches in the text, as (start, end) offsets into the text folded and
    without placeholders."""
    term = _fold(term)
    if not term.split():
        return []
    return [m.span() for m in _pattern(term, side).finditer(_fold(plain(text)))]


def occurs(term: str, text: str, *, side: Side) -> bool:
    term = _fold(term)
    if not term.split():
        return False
    return _pattern(term, side).search(_fold(plain(text))) is not None


@dataclass(frozen=True)
class LoweredTexts:
    """A book's texts lowercased and joined with newlines, built once and used to find
    the few blocks a term can occur in before the exact pattern is run on them."""

    joined: str
    starts: tuple[int, ...]

    @classmethod
    def of(cls, texts: Sequence[str]) -> "LoweredTexts":
        lowered = [_fold(plain(t)).lower() for t in texts]
        starts = [0, *accumulate(len(t) + 1 for t in lowered)][:-1]
        return cls("\n".join(lowered), tuple(starts))


def matching_blocks(
    term: str, texts: Sequence[str], lowered: LoweredTexts, *, side: Side
) -> list[int]:
    """Indexes into ``texts`` of the texts the term occurs in, in order."""
    words = _fold(term).lower().split()
    if not words:
        return []
    first = words[0]
    found: list[int] = []
    at = lowered.joined.find(first)
    while at != -1:
        index = bisect_right(lowered.starts, at) - 1
        if not found or found[-1] != index:
            found.append(index)
        at = lowered.joined.find(first, at + 1)
    return [i for i in found if occurs(term, texts[i], side=side)]
