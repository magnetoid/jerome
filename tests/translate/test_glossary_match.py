import time
import unicodedata

import pytest

from jerome.documents.model import PLACEHOLDER
from jerome.translate.glossary import (
    LoweredTexts,
    matching_blocks,
    normalise,
    occurs,
    plain,
    spans,
)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def nfd(text: str) -> str:
    return unicodedata.normalize("NFD", text)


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
        # A typographic apostrophe matches a straight one, in either direction, on either side.
        ("King's Landing", "They rode to King\u2019s Landing.", "source", True),
        ("King\u2019s Landing", "They rode to King's Landing.", "source", True),
        ("O'Brien", "Frau O\u2019Brien kam.", "target", True),
        ("O\u2019Brien", "Frau O'Brien kam.", "target", True),
        ("O'Brien", "Then O\u02bcBrien spoke.", "source", True),
        ("O\u2018Brien", "Then O'Brien spoke.", "source", True),
        # A composed letter matches the same letter decomposed, in either direction.
        (nfc("Hüter"), nfd("die Macht des Hüters"), "target", True),
        (nfd("Hüter"), nfc("die Macht des Hüters"), "target", True),
        (nfc("Hüter"), nfd("Der Hüter sprach."), "source", True),
        (nfd("Hüter"), nfc("Der Hüter sprach."), "source", True),
        # On the target side a word before the last may swap a German adjective ending.
        ("dunkles Haus", "im dunklen Haus", "target", True),
        ("dunkles Haus", "ein dunkel Haus", "target", False),  # "dunk" + "el" is no ending
        ("dunkle Haus", "im dunklem Haus", "target", True),
        ("schwarze Katze", "mit der schwarzen Katze", "target", True),
        ("Grauer Orden", "die Ritter des Grauen Ordens", "target", True),
        ("dunkles Haus", "im dunklen Hof", "target", False),
        ("Haus der Usher", "Haus des Usher", "target", False),  # "d" is too short a stem
        # The last word keeps the stricter rule, so a name's last letters still count.
        ("Roderich", "Roderick kam.", "target", False),
        ("Hüter", "die Hütten", "target", False),
        # The source side keeps the stricter rule.
        ("Grey Order", "the Grey Ordnance", "source", False),
        ("Warden", "The Warder spoke.", "source", False),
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


def test_matching_blocks_folds_apostrophes_and_composition():
    texts = ["King\u2019s Landing burned.", "No one.", nfd("Der Hüter sprach."), "King's Landing."]
    lowered = LoweredTexts.of(texts)
    assert matching_blocks("King's Landing", texts, lowered, side="source") == [0, 3]
    assert matching_blocks(nfc("Hüter"), texts, lowered, side="source") == [2]


def test_matching_blocks_is_fast_on_a_whole_book():
    para = " ".join(["word"] * 28) + " Warden Ilse of Marrow Keep."
    texts = [para] * 5000  # about 150 000 words
    lowered = LoweredTexts.of(texts)
    terms = [f"term{i}" for i in range(497)] + ["Warden", "Marrow Keep", "Ilse"]
    began = time.perf_counter()
    hits = [len(matching_blocks(t, texts, lowered, side="source")) for t in terms]
    assert time.perf_counter() - began < 2.0
    assert hits[-3:] == [5000, 5000, 5000] and hits[0] == 0


def test_spans_are_the_matches_in_the_plain_folded_text():
    text = "Roderick Usher and Roderick."
    assert spans("Roderick", text, side="source") == [(0, 8), (19, 27)]
    assert spans("Roderick Usher", text, side="source") == [(0, 14)]
    assert spans("Madeline", text, side="source") == []
