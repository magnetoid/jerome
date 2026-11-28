"""Glossary terms: adding, changing, listing, counting and copying them."""

import pytest
from sqlalchemy import func, select

from jerome.core.books import import_book
from jerome.core.glossary import (
    MAX_TERMS,
    accept_all,
    active_entries,
    add_suggestions,
    add_term,
    copy_terms,
    delete_term,
    list_terms,
    occurrences,
    update_term,
)
from jerome.core.translation import import_for_translation
from jerome.errors import Conflict, InvalidChangeError, NotFound
from jerome.orm import Book, GlossaryTerm
from jerome.translate.glossary import GlossaryEntry, ProposedTerm
from tests.fixtures.docx_builders import make_docx


def translated(
    session, storage, paragraphs=("First para.", "Second para."), src="en-GB", tgt="de-DE"
):
    t = import_for_translation(
        session,
        storage,
        filename="b.docx",
        data=make_docx(list(paragraphs)),
        source_variant=src,
        target_variant=tgt,
    )
    session.flush()
    return t


def add(session, book, source, target="X", **kw):
    return add_term(session, book.id, source=source, target=target, actor="a", **kw)


def test_add_term_is_active_and_normalised(session, tmp_storage):
    book = translated(session, tmp_storage)
    term = add(session, book, "  Grey  Order ", " Grauer Orden")
    assert (term.source, term.target) == ("Grey Order", "Grauer Orden")
    assert (term.status, term.origin, term.kind) == ("active", "manual", "term")


def test_duplicate_source_is_a_conflict(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Grey Order")
    with pytest.raises(Conflict):
        add(session, book, " Grey   Order ")


def test_lengths_and_kind_are_checked(session, tmp_storage):
    book = translated(session, tmp_storage)
    for kw in (
        {"source": " "},
        {"source": "A", "target": "x" * 201},
        {"source": "A", "note": "n" * 501},
        {"source": "A", "kind": "animal"},
    ):
        kw = {"target": "X", **kw}
        with pytest.raises(InvalidChangeError):
            add_term(session, book.id, actor="a", **kw)


def test_limit_of_500_terms(session, tmp_storage):
    book = translated(session, tmp_storage)
    session.add_all(
        GlossaryTerm(
            book_id=book.id,
            source=f"t{i}",
            target="x",
            kind="term",
            status="active",
            origin="manual",
            created_by="a",
        )
        for i in range(MAX_TERMS)
    )
    session.flush()
    with pytest.raises(Conflict, match="500"):
        add(session, book, "one more")


def test_update_changes_only_the_given_fields(session, tmp_storage):
    book = translated(session, tmp_storage)
    term = add(session, book, "Warden", "Hüter", note="a title")
    update_term(session, term.id, target="X")
    assert (term.source, term.target, term.note) == ("Warden", "X", "a title")
    update_term(session, term.id, note=None)
    assert term.note is None and term.target == "X"


def test_update_to_an_existing_source_is_a_conflict_and_changes_nothing(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Warden")
    other = add(session, book, "Order", "Orden")
    with pytest.raises(Conflict):
        update_term(session, other.id, source="Warden", target="Changed")
    session.refresh(other)
    assert (other.source, other.target) == ("Order", "Orden")


def test_accept_makes_a_suggestion_active_and_nothing_goes_back(session, tmp_storage):
    book = translated(session, tmp_storage)
    add_suggestions(session, book.id, [ProposedTerm("Warden", "Hüter", "term", None)], actor="a")
    term = list_terms(session, book.id)[0]
    assert term.status == "suggested"
    update_term(session, term.id, status="active")
    assert term.status == "active"
    with pytest.raises(InvalidChangeError):
        update_term(session, term.id, status="suggested")


def test_delete_term(session, tmp_storage):
    book = translated(session, tmp_storage)
    term = add(session, book, "Warden")
    delete_term(session, term.id)
    assert list_terms(session, book.id) == []
    with pytest.raises(NotFound):
        delete_term(session, term.id)


def test_accept_all_returns_the_count(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Active")
    proposed = [ProposedTerm(s, "x", "term", None) for s in ("A", "B", "C")]
    add_suggestions(session, book.id, proposed, actor="a")
    assert accept_all(session, book.id) == 3
    assert accept_all(session, book.id) == 0
    assert {t.status for t in list_terms(session, book.id)} == {"active"}


def test_list_puts_suggestions_first_then_by_source(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Zed")
    add(session, book, "Abe")
    add_suggestions(
        session,
        book.id,
        [ProposedTerm("Yan", "x", "term", None), ProposedTerm("Bo", "x", "term", None)],
        actor="a",
    )
    assert [t.source for t in list_terms(session, book.id)] == ["Bo", "Yan", "Abe", "Zed"]


def test_active_entries_leaves_out_suggestions_and_sorts(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Zed", "Z", note="n")
    add(session, book, "Abe", "A")
    add_suggestions(session, book.id, [ProposedTerm("Mid", "x", "term", None)], actor="a")
    assert active_entries(session, book.id) == (
        GlossaryEntry("Abe", "A", None),
        GlossaryEntry("Zed", "Z", "n"),
    )
    proofread = import_book(
        session, tmp_storage, filename="p.docx", data=make_docx(["Hello."]), variant="en-US"
    )
    session.flush()
    assert active_entries(session, proofread.id) == ()


def test_occurrences_counts_source_blocks(session, tmp_storage):
    book = translated(session, tmp_storage, ["The Warden came.", "Nobody.", "The Warden's hat."])
    here = add(session, book, "Warden")
    absent = add(session, book, "Dragon")
    assert occurrences(session, book.id, [here, absent]) == {here.id: 2, absent.id: 0}


def test_add_suggestions_skips_existing_sources_and_stops_at_the_limit(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Warden")
    n = add_suggestions(
        session,
        book.id,
        [ProposedTerm("Warden", "x", "term", None), ProposedTerm("Order", "y", "person", "n")],
        actor="a",
    )
    assert n == 1
    order = next(t for t in list_terms(session, book.id) if t.source == "Order")
    assert (order.status, order.origin, order.kind, order.note) == (
        "suggested",
        "ai",
        "person",
        "n",
    )
    many = [ProposedTerm(f"m{i}", "x", "term", None) for i in range(MAX_TERMS)]
    assert add_suggestions(session, book.id, many, actor="a") == MAX_TERMS - 2
    total = session.scalar(
        select(func.count()).select_from(GlossaryTerm).where(GlossaryTerm.book_id == book.id)
    )
    assert total == MAX_TERMS


def test_copy_takes_active_terms_of_the_same_language_pair(session, tmp_storage):
    old = translated(session, tmp_storage)
    new = translated(session, tmp_storage, src="en-US", tgt="de-AT")
    add(session, old, "Warden", "Hüter", note="title")
    add(session, old, "Order", "Orden")
    add(session, old, "Keep", "Burg")
    add_suggestions(session, old.id, [ProposedTerm("Maybe", "x", "term", None)], actor="a")
    add(session, new, "Order", "Eigen")
    assert copy_terms(session, new.id, old.id, actor="b") == (2, 1)
    terms = {t.source: t for t in list_terms(session, new.id)}
    assert set(terms) == {"Warden", "Order", "Keep"}
    assert (terms["Warden"].status, terms["Warden"].origin) == ("active", "copied")
    assert terms["Warden"].note == "title"
    assert terms["Order"].target == "Eigen"


def test_copy_from_another_pair_or_from_itself_is_a_conflict(session, tmp_storage):
    book = translated(session, tmp_storage)
    reverse = translated(session, tmp_storage, src="de-DE", tgt="en-GB")
    with pytest.raises(Conflict):
        copy_terms(session, book.id, reverse.id, actor="a")
    with pytest.raises(Conflict):
        copy_terms(session, book.id, book.id, actor="a")


def test_glossary_is_refused_on_other_books(session, tmp_storage):
    proofread = import_book(
        session, tmp_storage, filename="p.docx", data=make_docx(["Hello."]), variant="en-US"
    )
    book = translated(session, tmp_storage)
    for book_id in (proofread.id, book.source_book_id):
        with pytest.raises(Conflict):
            add_term(session, book_id, source="A", target="B", actor="a")
        with pytest.raises(Conflict):
            list_terms(session, book_id)


def test_terms_go_with_their_book(session, tmp_storage):
    book = translated(session, tmp_storage)
    add(session, book, "Warden")
    session.flush()
    session.execute(Book.__table__.delete().where(Book.id == book.id))
    count = session.scalar(select(func.count()).select_from(GlossaryTerm))
    assert count == 0


def test_every_kind_of_the_vocabulary_is_accepted(session, tmp_storage):
    book = translated(session, tmp_storage)
    for kind in ("person", "place", "organisation", "title", "term"):
        assert add(session, book, f"S {kind}", kind=kind).kind == kind


def test_copy_that_would_pass_the_limit_is_a_conflict_and_copies_nothing(session, tmp_storage):
    old = translated(session, tmp_storage)
    new = translated(session, tmp_storage, src="en-US", tgt="de-AT")
    session.add_all(
        GlossaryTerm(
            book_id=old.id,
            source=f"t{i}",
            target="x",
            kind="term",
            status="active",
            origin="manual",
            created_by="a",
        )
        for i in range(MAX_TERMS)
    )
    add(session, new, "other")
    session.flush()
    with pytest.raises(Conflict, match="500"):
        copy_terms(session, new.id, old.id, actor="b")
    assert [t.source for t in list_terms(session, new.id)] == ["other"]
