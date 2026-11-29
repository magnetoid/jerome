"""The glossary of a translated book: terms the translation must render the same way.

Every function that inserts locks the book's row first, so the 500-term limit check and the
insert are one step.
"""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from jerome.core.suggestions import DECIDED, text_with_changes
from jerome.core.translation import ensure_not_source
from jerome.errors import Conflict, InvalidChangeError, NotFound
from jerome.orm import (
    GLOSSARY_KINDS,
    Block,
    Book,
    Chapter,
    GlossaryTerm,
    StyleSheetRow,
    Suggestion,
)
from jerome.translate.glossary import (
    GlossaryEntry,
    LoweredTexts,
    ProposedTerm,
    matching_blocks,
    normalise,
    occurs,
    spans,
)

MAX_TERMS = 500
MAX_TERM_LENGTH = 200
MAX_NOTE_LENGTH = 500

__all__ = [
    "MAX_TERMS",
    "accept_all",
    "active_entries",
    "add_suggestions",
    "add_term",
    "check",
    "copy_terms",
    "delete_term",
    "has_room",
    "list_terms",
    "occurrences",
    "translation_book",
    "update_term",
]


def translation_book(session: Session, book_id: int) -> Book:
    """The translated book, or Conflict for a source book or a proofread-only book."""
    book = session.get(Book, book_id)
    if book is None:
        raise NotFound(f"book {book_id} not found")
    ensure_not_source(session, book_id)
    if book.work != "translate":
        raise Conflict(f"book {book_id} is not a translation project")
    return book


def _locked_book(session: Session, book_id: int) -> Book:
    book = translation_book(session, book_id)
    session.execute(select(Book.id).where(Book.id == book_id).with_for_update())
    return book


def _count(session: Session, book_id: int) -> int:
    stmt = select(func.count()).select_from(GlossaryTerm).where(GlossaryTerm.book_id == book_id)
    return session.scalar(stmt) or 0


def has_room(session: Session, book_id: int) -> bool:
    """Whether the book's glossary can take one more term (it holds fewer than MAX_TERMS)."""
    return _count(session, book_id) < MAX_TERMS


def _check_text(field: str, value: str, *, limit: int, required: bool) -> str:
    if required:
        value = normalise(value)
        if not value:
            raise InvalidChangeError(f"{field} must not be empty")
    if len(value) > limit:
        raise InvalidChangeError(f"{field} must be at most {limit} characters")
    return value


def _check_kind(kind: str) -> None:
    if kind not in GLOSSARY_KINDS:
        raise InvalidChangeError(f"kind must be one of {', '.join(GLOSSARY_KINDS)}")


def _check_note(note: str | None) -> str | None:
    if note is None:
        return None
    note = note.strip()
    return _check_text("note", note, limit=MAX_NOTE_LENGTH, required=False) or None


def _term(session: Session, term_id: int) -> GlossaryTerm:
    term = session.get(GlossaryTerm, term_id)
    if term is None:
        raise NotFound(f"glossary term {term_id} not found")
    return term


def _source_taken(session: Session, book_id: int, source: str, *, except_id: int | None) -> bool:
    stmt = select(GlossaryTerm.id).where(
        GlossaryTerm.book_id == book_id, GlossaryTerm.source == source
    )
    if except_id is not None:
        stmt = stmt.where(GlossaryTerm.id != except_id)
    return session.scalar(stmt) is not None


def list_terms(session: Session, book_id: int) -> list[GlossaryTerm]:
    translation_book(session, book_id)
    stmt = (
        select(GlossaryTerm)
        .where(GlossaryTerm.book_id == book_id)
        .order_by(
            case((GlossaryTerm.status == "suggested", 0), else_=1),
            GlossaryTerm.source,
            GlossaryTerm.id,
        )
    )
    return list(session.scalars(stmt))


def active_entries(session: Session, book_id: int) -> tuple[GlossaryEntry, ...]:
    """The active terms for the model and the checks; empty for a book without a glossary."""
    stmt = (
        select(GlossaryTerm.source, GlossaryTerm.target, GlossaryTerm.note)
        .where(GlossaryTerm.book_id == book_id, GlossaryTerm.status == "active")
        .order_by(GlossaryTerm.source, GlossaryTerm.id)
    )
    return tuple(GlossaryEntry(s, t, n) for s, t, n in session.execute(stmt))


def occurrences(session: Session, book_id: int, terms: Sequence[GlossaryTerm]) -> dict[int, int]:
    """Term id -> the number of source-book blocks the term's source occurs in."""
    book = translation_book(session, book_id)
    stmt = (
        select(Block.text)
        .where(Block.book_id == book.source_book_id)
        .order_by(Block.chapter_id, Block.ordinal, Block.id)
    )
    texts = list(session.scalars(stmt))
    lowered = LoweredTexts.of(texts)
    return {t.id: len(matching_blocks(t.source, texts, lowered, side="source")) for t in terms}


def _only_inside_longer(term: GlossaryTerm, here: Sequence[GlossaryTerm], text: str) -> bool:
    """Whether every match of the term's source in this source text lies inside a match of a
    longer active term found in it too ("Roderick" inside "Roderick Usher"), which is checked
    instead. ``here`` is the active terms found in this text."""
    longer = [o for o in here if len(o.source) > len(term.source)]
    if not longer:
        return False
    outer = [s for o in longer for s in spans(o.source, text, side="source")]
    return all(
        any(a <= start and end <= b and (b - a) > (end - start) for a, b in outer)
        for start, end in spans(term.source, text, side="source")
    )


def check(session: Session, book_id: int, *, limit: int = 200) -> dict[str, Any]:
    """The translated paragraphs that do not use an active term's target, in book order, then
    by the term's source; at most ``limit`` of them, with the true total beside them.

    Only ``done`` paragraphs are checked, on their current text: the block's text with the
    accepted and edited proofreading suggestions applied. Nothing is stored."""
    translation_book(session, book_id)
    terms = list(
        session.scalars(
            select(GlossaryTerm)
            .where(GlossaryTerm.book_id == book_id, GlossaryTerm.status == "active")
            .order_by(GlossaryTerm.source, GlossaryTerm.id)
        )
    )
    if not terms:
        return {"total": 0, "misses": []}
    done = session.execute(
        select(Block.id, Block.chapter_id, Block.text, Block.source_block_id)
        .join(Chapter, Chapter.id == Block.chapter_id)
        .where(
            Block.book_id == book_id,
            Block.translation_status == "done",
            Block.source_block_id.is_not(None),
        )
        .order_by(Chapter.ordinal, Block.ordinal, Block.id)
    ).all()
    source_texts = dict(
        session.execute(
            select(Block.id, Block.text).where(Block.id.in_([r.source_block_id for r in done]))
        ).all()
    )
    texts = [source_texts[r.source_block_id] for r in done]
    lowered = LoweredTexts.of(texts)
    found = {t.id: matching_blocks(t.source, texts, lowered, side="source") for t in terms}
    candidates = {i for blocks in found.values() for i in blocks}
    decided: dict[int, list[Suggestion]] = {}
    stmt = select(Suggestion).where(
        Suggestion.block_id.in_([done[i].id for i in candidates]),
        Suggestion.status.in_(DECIDED),
    )
    for s in session.scalars(stmt):
        decided.setdefault(s.block_id, []).append(s)
    current = {i: text_with_changes(done[i].text, decided.get(done[i].id, ())) for i in candidates}
    here: dict[int, list[GlossaryTerm]] = {}
    for term in terms:
        for i in found[term.id]:
            here.setdefault(i, []).append(term)
    misses = []
    for term in terms:
        for i in found[term.id]:
            if _only_inside_longer(term, here[i], texts[i]):
                continue
            if not occurs(term.target, current[i], side="target"):
                misses.append((i, term))
    misses.sort(key=lambda m: m[0])  # stable: terms are already in source order
    return {
        "total": len(misses),
        "misses": [
            {
                "term": {"id": t.id, "source": t.source, "target": t.target},
                "chapter_id": done[i].chapter_id,
                "block_id": done[i].id,
                "source_text": texts[i],
                "text": current[i],
            }
            for i, t in misses[:limit]
        ],
    }


def add_term(
    session: Session,
    book_id: int,
    *,
    source: str,
    target: str,
    note: str | None = None,
    kind: str = "term",
    actor: str,
    origin: str = "manual",
) -> GlossaryTerm:
    source = _check_text("source", source, limit=MAX_TERM_LENGTH, required=True)
    target = _check_text("target", target, limit=MAX_TERM_LENGTH, required=True)
    note = _check_note(note)
    _check_kind(kind)
    _locked_book(session, book_id)
    if _count(session, book_id) >= MAX_TERMS:
        raise Conflict(f"a glossary holds at most {MAX_TERMS} terms")
    if _source_taken(session, book_id, source, except_id=None):
        raise Conflict(f"the glossary already has a term {source!r}")
    term = GlossaryTerm(
        book_id=book_id,
        source=source,
        target=target,
        note=note,
        kind=kind,
        status="active",
        origin=origin,
        created_by=actor,
    )
    session.add(term)
    session.flush()
    return term


def update_term(session: Session, term_id: int, **changes: Any) -> GlossaryTerm:
    """Change the given fields (source, target, note, kind, status); the others stay."""
    unknown = set(changes) - {"source", "target", "note", "kind", "status"}
    if unknown:
        raise InvalidChangeError(f"cannot change {', '.join(sorted(unknown))}")
    term = _term(session, term_id)
    _locked_book(session, term.book_id)
    session.refresh(term)
    values: dict[str, Any] = {}
    if "source" in changes:
        values["source"] = _check_text(
            "source", changes["source"], limit=MAX_TERM_LENGTH, required=True
        )
        if _source_taken(session, term.book_id, values["source"], except_id=term.id):
            raise Conflict(f"the glossary already has a term {values['source']!r}")
    if "target" in changes:
        values["target"] = _check_text(
            "target", changes["target"], limit=MAX_TERM_LENGTH, required=True
        )
    if "note" in changes:
        values["note"] = _check_note(changes["note"])
    if "kind" in changes:
        _check_kind(changes["kind"])
        values["kind"] = changes["kind"]
    if "status" in changes:
        if changes["status"] != "active":
            raise InvalidChangeError("a term can be made active; it cannot go back to suggested")
        values["status"] = "active"
    for field, value in values.items():
        setattr(term, field, value)
    session.flush()
    return term


def delete_term(session: Session, term_id: int) -> None:
    session.delete(_term(session, term_id))
    session.flush()


def accept_all(session: Session, book_id: int) -> int:
    """Make every suggested term active; how many were."""
    _locked_book(session, book_id)
    result = session.execute(
        update(GlossaryTerm)
        .where(GlossaryTerm.book_id == book_id, GlossaryTerm.status == "suggested")
        .values(status="active", updated_at=func.now())
    )
    session.expire_all()
    return result.rowcount


def _language_pair(session: Session, book: Book) -> tuple[str, str]:
    variants = session.scalars(
        select(StyleSheetRow.variant)
        .where(StyleSheetRow.book_id.in_([book.source_book_id, book.id]))
        .order_by(case((StyleSheetRow.book_id == book.id, 1), else_=0))
    ).all()
    source, target = variants
    return source[:2], target[:2]


def copy_terms(session: Session, book_id: int, from_book_id: int, *, actor: str) -> tuple[int, int]:
    """Copy the active terms of another translation of the same language pair; terms whose
    source the glossary already has are skipped. (added, skipped)."""
    book = _locked_book(session, book_id)
    if from_book_id == book_id:
        raise Conflict("cannot copy a glossary into itself")
    other = translation_book(session, from_book_id)
    if _language_pair(session, other) != _language_pair(session, book):
        raise Conflict("the other book translates between a different pair of languages")
    stmt = (
        select(GlossaryTerm)
        .where(GlossaryTerm.book_id == from_book_id, GlossaryTerm.status == "active")
        .order_by(GlossaryTerm.source, GlossaryTerm.id)
    )
    existing = set(
        session.scalars(select(GlossaryTerm.source).where(GlossaryTerm.book_id == book_id))
    )
    wanted = list(session.scalars(stmt))
    new_terms = [t for t in wanted if t.source not in existing]
    if len(existing) + len(new_terms) > MAX_TERMS:
        raise Conflict(f"copying {len(new_terms)} terms would pass the limit of {MAX_TERMS} terms")
    for t in new_terms:
        _insert(session, book_id, t.source, t.target, t.note, t.kind, "active", "copied", actor)
    return len(new_terms), len(wanted) - len(new_terms)


def _insert(
    session: Session,
    book_id: int,
    source: str,
    target: str,
    note: str | None,
    kind: str,
    status: str,
    origin: str,
    actor: str,
) -> int:
    result = session.execute(
        insert(GlossaryTerm)
        .values(
            book_id=book_id,
            source=source,
            target=target,
            note=note,
            kind=kind,
            status=status,
            origin=origin,
            created_by=actor,
        )
        .on_conflict_do_nothing(index_elements=["book_id", "source"])
        .returning(GlossaryTerm.id)
    )
    return 1 if result.first() is not None else 0


def add_suggestions(
    session: Session, book_id: int, terms: Sequence[ProposedTerm], *, actor: str
) -> int:
    """Save the model's proposed terms as suggestions; sources the glossary already has and
    malformed proposals are skipped, and nothing goes past the limit. Rows inserted."""
    _locked_book(session, book_id)
    room = MAX_TERMS - _count(session, book_id)
    inserted = 0
    for t in terms:
        if room <= 0:
            break
        try:
            source = _check_text("source", t.source, limit=MAX_TERM_LENGTH, required=True)
            target = _check_text("target", t.target, limit=MAX_TERM_LENGTH, required=True)
            note = _check_note(t.note)
            _check_kind(t.kind)
        except InvalidChangeError:
            continue
        n = _insert(session, book_id, source, target, note, t.kind, "suggested", "ai", actor)
        room -= n
        inserted += n
    return inserted
