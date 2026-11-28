import time

import pytest

from jerome.documents.model import PLACEHOLDER
from jerome.translate.glossary import LoweredTexts, matching_blocks, normalise, occurs, plain


@pytest.mark.parametrize(
    ("term", "text", "side", "expected"),
    [
        ("Warden", "The Warden spoke.", "source", True),
        ("Warden", "The Wardens spoke.", "source", True),
        ("Warden", "The Warden's hat.", "source", True),
        ("Warden", "The Wardenship ended.", "source", False),  # four more letters
        ("Hüter", "die Macht des Hüters", "target", True),
        ("Hüter", "mit den Hütern", "target", True),
        ("art", "a party", "source", False),  # word boundary at the start
        ("Order", "an order came", "source", False),  # uppercase term: case-sensitive
        ("Order", "the Order came", "source", True),
        ("warden", "Warden of the north", "source", True),  # lowercase term: any casing
        ("Hüter", "DER HÜTER", "target", True),  # target side: always case-insensitive
        ("Grey Order", "the Grey  Order's men", "source", True),  # any whitespace between words
        ("Grey Order", "the Grey and Order", "source", False),
        ("Dr. No", "Then Dr. No arrived.", "source", True),
        ("C++", "written in C++ long ago", "source", True),
        ("Dr. No", "Then Dr, No arrived.", "source", False),
    ],
)
def test_occurs(term, text, side, expected):
    assert occurs(term, text, side=side) is expected


def test_placeholders_are_not_part_of_the_text():
    assert plain(f"Ward{PLACEHOLDER}en") == "Warden"
    assert occurs("Warden", f"The Warden{PLACEHOLDER} spoke", side="source")


def test_normalise_trims_and_collapses_whitespace():
    assert normalise("  Grey \t\n Order ") == "Grey Order"


def test_matching_blocks_gives_each_block_once_in_order():
    texts = ["The Warden and the Warden.", "No one.", "A warden? No: the Warden's."]
    assert matching_blocks("Warden", texts, LoweredTexts.of(texts), side="source") == [0, 2]


def test_matching_blocks_is_fast_on_a_whole_book():
    para = " ".join(["word"] * 28) + " Warden Ilse of Marrow Keep."
    texts = [para] * 5000  # about 150 000 words
    lowered = LoweredTexts.of(texts)
    terms = [f"term{i}" for i in range(497)] + ["Warden", "Marrow Keep", "Ilse"]
    began = time.perf_counter()
    hits = [len(matching_blocks(t, texts, lowered, side="source")) for t in terms]
    assert time.perf_counter() - began < 2.0
    assert hits[-3:] == [5000, 5000, 5000] and hits[0] == 0
