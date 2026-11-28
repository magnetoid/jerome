"""A translated book's glossary: the names and terms the translation model must render the
same way every time. Only an accepted (active) term reaches a model."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from jerome.api.deps import SessionDep, current_actor, get_registry
from jerome.api.schemas import (
    GlossaryCopyIn,
    GlossaryOut,
    GlossaryTermIn,
    GlossaryTermOut,
    GlossaryTermPatch,
)
from jerome.core import glossary
from jerome.models import Registry
from jerome.orm import GlossaryTerm

router = APIRouter()

RegistryDep = Annotated[Registry, Depends(get_registry)]
ActorDep = Annotated[str, Depends(current_actor)]


def term_json(term: GlossaryTerm, occurrences: int) -> dict[str, Any]:
    return {
        "id": term.id,
        "book_id": term.book_id,
        "source": term.source,
        "target": term.target,
        "note": term.note,
        "kind": term.kind,
        "status": term.status,
        "origin": term.origin,
        "occurrences": occurrences,
        "created_at": term.created_at,
        "updated_at": term.updated_at,
    }


def _one(session, term: GlossaryTerm) -> dict[str, Any]:
    counts = glossary.occurrences(session, term.book_id, [term])
    return term_json(term, counts[term.id])


@router.get("/books/{book_id}/glossary", response_model=GlossaryOut)
def get_glossary(book_id: int, session: SessionDep, registry: RegistryDep):
    """The book's terms, suggested first, each with the number of source paragraphs it occurs
    in. ``translation_service`` is true when the book's translate model is a translation
    service such as DeepL: it cannot take a glossary, so the terms are not sent to it."""
    book = glossary.translation_book(session, book_id)
    terms = glossary.list_terms(session, book_id)
    counts = glossary.occurrences(session, book_id, terms)
    chosen = registry.for_pass("translate", local_only=book.local_only)
    return {
        "terms": [term_json(t, counts[t.id]) for t in terms],
        "active": sum(1 for t in terms if t.status == "active"),
        "suggested": sum(1 for t in terms if t.status == "suggested"),
        "limit": glossary.MAX_TERMS,
        "translation_service": chosen is not None and hasattr(chosen[0], "translate_texts"),
    }


@router.post("/books/{book_id}/glossary/terms", status_code=201, response_model=GlossaryTermOut)
def add_term(book_id: int, body: GlossaryTermIn, session: SessionDep, actor: ActorDep):
    term = glossary.add_term(session, book_id, actor=actor, **body.model_dump())
    return _one(session, term)


@router.patch("/glossary-terms/{term_id}", response_model=GlossaryTermOut)
def update_term(term_id: int, body: GlossaryTermPatch, session: SessionDep):
    """Change the fields sent; the others stay. ``"note": null`` clears the note, and the
    only ``status`` accepted is ``"active"`` (accepting a suggestion)."""
    term = glossary.update_term(session, term_id, **body.model_dump(exclude_unset=True))
    return _one(session, term)


@router.delete("/glossary-terms/{term_id}", status_code=204)
def delete_term(term_id: int, session: SessionDep):
    glossary.delete_term(session, term_id)
    return Response(status_code=204)


@router.post("/books/{book_id}/glossary/accept-all")
def accept_all(book_id: int, session: SessionDep):
    return {"accepted": glossary.accept_all(session, book_id)}


@router.post("/books/{book_id}/glossary/copy")
def copy_glossary(book_id: int, body: GlossaryCopyIn, session: SessionDep, actor: ActorDep):
    added, skipped = glossary.copy_terms(session, book_id, body.from_book_id, actor=actor)
    return {"added": added, "skipped": skipped}


@router.get("/books/{book_id}/glossary/check")
def check_glossary(book_id: int, session: SessionDep):
    """The translated paragraphs that do not use an active term's target. Advice only: it
    never blocks an export."""
    return glossary.check(session, book_id)
