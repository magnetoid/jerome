"""Glossary matching: does a term occur in a text? Pure functions, no database.

A term matches at a word start and may carry up to three more letters (an inflection:
"Warden" finds "Wardens", "Hüter" finds "Hütern"), but not a longer word ("Wardenship").
Words of a term are separated by any whitespace. On the source side an uppercase letter in
the term makes the match case-sensitive; on the target side it never is.
"""

import re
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


@lru_cache(maxsize=2048)
def _pattern(term: str, ignore_case: bool) -> re.Pattern[str]:
    words = r"\s+".join(re.escape(w) for w in term.split())
    return re.compile(rf"(?<!\w){words}\w{{0,3}}(?!\w)", re.IGNORECASE if ignore_case else 0)


def _ignores_case(term: str, side: Side) -> bool:
    return side == "target" or term == term.lower()


def occurs(term: str, text: str, *, side: Side) -> bool:
    if not term.split():
        return False
    return _pattern(term, _ignores_case(term, side)).search(plain(text)) is not None


@dataclass(frozen=True)
class LoweredTexts:
    """A book's texts lowercased and joined with newlines, built once and used to find
    the few blocks a term can occur in before the exact pattern is run on them."""

    joined: str
    starts: tuple[int, ...]

    @classmethod
    def of(cls, texts: Sequence[str]) -> "LoweredTexts":
        lowered = [plain(t).lower() for t in texts]
        starts = [0, *accumulate(len(t) + 1 for t in lowered)][:-1]
        return cls("\n".join(lowered), tuple(starts))


def matching_blocks(
    term: str, texts: Sequence[str], lowered: LoweredTexts, *, side: Side
) -> list[int]:
    """Indexes into ``texts`` of the texts the term occurs in, in order."""
    words = term.lower().split()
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
