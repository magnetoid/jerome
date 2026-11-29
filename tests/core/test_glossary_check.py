"""The check after translating: done paragraphs that do not use an active glossary term."""

import pytest
from sqlalchemy import select

import jerome.core.glossary as core_glossary
from jerome.core.glossary import check
from jerome.core.suggestions import decide
from jerome.errors import Conflict
from jerome.orm import Block
from tests.core.test_glossary import add, translated
from tests.fixtures.suggestions import add_one


def translated_blocks(session, book):
    return list(session.scalars(select(Block).where(Block.book_id == book.id).order_by(Block.id)))


def set_translations(session, book, texts, status="done"):
    blocks = translated_blocks(session, book)
    for block, text in zip(blocks, texts, strict=True):
        block.text = text
        block.translation_status = status
    session.flush()
    return blocks


def warden_book(session, tmp_storage, translation="Der Wächter sprach.", status="done"):
    book = translated(session, tmp_storage, ["The Warden spoke."])
    term = add(session, book, "Warden", "Hüter")
    (block,) = set_translations(session, book, [translation], status)
    return book, term, block


def test_a_paragraph_that_uses_another_wording_is_a_miss(session, tmp_storage):
    book, term, block = warden_book(session, tmp_storage)
    result = check(session, book.id)
    assert result == {
        "total": 1,
        "misses": [
            {
                "term": {"id": term.id, "source": "Warden", "target": "Hüter"},
                "chapter_id": block.chapter_id,
                "block_id": block.id,
                "source_text": "The Warden spoke.",
                "text": "Der Wächter sprach.",
            }
        ],
    }


def test_an_inflected_form_is_a_hit(session, tmp_storage):
    book, _, _ = warden_book(session, tmp_storage, "die Worte des Hüters")
    assert check(session, book.id) == {"total": 0, "misses": []}


@pytest.mark.parametrize("status", ["pending", "flagged", "kept"])
def test_only_done_paragraphs_are_checked(session, tmp_storage, status):
    book, _, _ = warden_book(session, tmp_storage, status=status)
    assert check(session, book.id) == {"total": 0, "misses": []}


def test_suggested_terms_are_not_checked(session, tmp_storage):
    book, term, _ = warden_book(session, tmp_storage)
    term.status = "suggested"
    session.flush()
    assert check(session, book.id) == {"total": 0, "misses": []}


def test_a_term_kept_as_written_is_checked_too(session, tmp_storage):
    book = translated(session, tmp_storage, ["Ilse waited."])
    add(session, book, "Ilse", "Ilse")
    set_translations(session, book, ["Die Frau wartete."])
    assert check(session, book.id)["total"] == 1


def test_a_paragraph_fixed_in_proofreading_is_no_longer_a_miss(session, tmp_storage):
    book, _, block = warden_book(session, tmp_storage)
    s = add_one(session, block, 4, 11, "Wächter", "Hüter")
    miss = check(session, book.id)["misses"]
    assert [m["text"] for m in miss] == ["Der Wächter sprach."]
    decide(session, s.id, "accept", actor="a")
    assert check(session, book.id) == {"total": 0, "misses": []}


def test_misses_come_in_book_order_and_stop_at_the_limit(session, tmp_storage):
    book = translated(session, tmp_storage, ["The Warden one.", "The Warden two.", "The Warden 3."])
    add(session, book, "Warden", "Hüter")
    blocks = set_translations(session, book, ["Eins.", "Zwei.", "Drei."])
    result = check(session, book.id, limit=2)
    assert result["total"] == 3
    assert [m["block_id"] for m in result["misses"]] == [b.id for b in blocks[:2]]


def test_each_term_is_matched_once(session, tmp_storage, monkeypatch):
    book = translated(session, tmp_storage, ["The Warden met Ilse.", "Ilse left."])
    add(session, book, "Warden", "Hüter")
    add(session, book, "Ilse", "Ilse")
    set_translations(session, book, ["Der Wächter traf Ilse.", "Sie ging."])
    matched = []
    original = core_glossary.matching_blocks

    def counting(term, *args, **kwargs):
        matched.append(term)
        return original(term, *args, **kwargs)

    monkeypatch.setattr(core_glossary, "matching_blocks", counting)
    assert check(session, book.id)["total"] == 2
    assert sorted(matched) == ["Ilse", "Warden"]


def test_an_inflected_multi_word_target_is_a_hit(session, tmp_storage):
    book = translated(session, tmp_storage, ["The dark house stood."])
    add(session, book, "dark house", "dunkles Haus")
    set_translations(session, book, ["Im dunklen Haus war es still."])
    assert check(session, book.id) == {"total": 0, "misses": []}


def test_a_term_inside_a_longer_term_is_not_checked_there(session, tmp_storage):
    book = translated(
        session, tmp_storage, ["Roderick Usher waited.", "Roderick Usher and Roderick."]
    )
    add(session, book, "Roderick", "Roderich")
    longer = add(session, book, "Roderick Usher", "Roderick Usher")
    blocks = set_translations(
        session, book, ["Roderick Usher wartete.", "Roderick Usher und Roderick."]
    )
    result = check(session, book.id)
    # Block one has Roderick only inside Roderick Usher; block two also has it alone.
    assert [(m["block_id"], m["term"]["source"]) for m in result["misses"]] == [
        (blocks[1].id, "Roderick")
    ]
    assert longer.status == "active"


def test_check_is_refused_on_a_book_that_is_not_a_translation(session, tmp_storage):
    book = translated(session, tmp_storage)
    with pytest.raises(Conflict):
        check(session, book.source_book_id)
