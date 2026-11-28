"""Glossary tools: the REST /v1 glossary handlers and their JSON.

A tool builds the route's own request model first (``GlossaryTermIn``, ``GlossaryTermPatch``,
``GlossaryCopyIn``, ``JobIn``), so bad input is refused as REST refuses it, then calls the
route function. Only an accepted (active) term is ever sent to a translation model.
"""

from decimal import Decimal
from typing import Any, Literal

from mcp.types import ToolAnnotations

from jerome.api import routes_glossary, routes_jobs
from jerome.api.routes_jobs import JobIn
from jerome.api.schemas import (
    GlossaryCopyIn,
    GlossaryOut,
    GlossaryTermIn,
    GlossaryTermOut,
    GlossaryTermPatch,
)
from jerome.core.agent_actions import record_action
from jerome.errors import InvalidChangeError, NotFound
from jerome.mcp.context import ToolContext, call
from jerome.mcp.rest import READ_ONLY, rest_json
from jerome.mcp.server import mcp
from jerome.mcp.tools_books import SETTING
from jerome.mcp.tools_translation import CALLS_MODEL
from jerome.orm import GlossaryTerm

# Accepting suggestions only changes their status; copying adds terms: neither is repeatable
# as a no-op, and neither destroys anything.
ADDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False)
DELETES = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False)

Kind = Literal["person", "place", "organisation", "title", "term"]


def _term_of(c: ToolContext, book_id: int, term_id: int) -> GlossaryTerm:
    term = c.session.get(GlossaryTerm, term_id)
    if term is None or term.book_id != book_id:
        raise NotFound(f"glossary term {term_id} in book {book_id}")
    return term


@mcp.tool(annotations=READ_ONLY)
def get_glossary(book_id: int) -> dict[str, Any]:
    """Get a translated book's glossary (`book_id` from `list_books`, a book imported with
    `work` `translate`): the `terms` that tell the translation model how to render names and
    terms, suggested ones first, each with its `id`, `source`, `target`, `note`, `kind`
    (person, place, organisation, title or term), `status` (`suggested` by the AI proposal
    or `active`), `origin` (manual, ai or copied) and `occurrences` (source paragraphs it
    appears in). Only active terms are used; a suggestion has no effect until it is
    accepted. `active` and `suggested` count them, `limit` is the most terms a book holds,
    and `translation_service` is true when the book's translate model is a translation
    service such as DeepL, which cannot take a glossary. Same JSON as GET
    /v1/books/{id}/glossary."""

    def body(c: ToolContext) -> dict[str, Any]:
        return rest_json(routes_glossary.get_glossary(book_id, c.session, c.registry), GlossaryOut)

    return call(body)


@mcp.tool(annotations=SETTING)
def set_glossary_term(
    book_id: int,
    term_id: int | None = None,
    source: str | None = None,
    target: str | None = None,
    note: str | None = None,
    kind: Kind | None = None,
    status: Literal["active"] | None = None,
) -> dict[str, Any]:
    """Add a term to a translated book's glossary, or change one. `book_id` from
    `list_books`. Without `term_id` it adds an active term: `source` (the name or term as
    the source book has it) and `target` (how it must be rendered), each up to 200
    characters, are required; `note` (up to 500 characters) and `kind` (person, place,
    organisation, title or term, default term) are optional. A source the glossary already
    has is refused, and a book holds at most 500 terms. With `term_id` (from `get_glossary`)
    it changes that term: the fields you give are changed, the others stay; an empty `note`
    clears the note; `status` `active` accepts a suggested term. Free of cost; the terms
    take effect the next time the book's paragraphs are translated (paragraphs already
    translated keep their text; `check_glossary` lists the ones that do not match). Returns
    the term. Same as POST /v1/books/{id}/glossary/terms and PATCH /v1/glossary-terms/{id}.
    Logged in the Janus activity log."""

    def body(c: ToolContext) -> dict[str, Any]:
        fields = {
            k: v
            for k, v in {
                "source": source,
                "target": target,
                "note": note,
                "kind": kind,
                "status": status,
            }.items()
            if v is not None
        }
        if term_id is None:
            if status is not None:
                raise InvalidChangeError("status can only be set on an existing term")
            request = GlossaryTermIn(**fields)
            term = rest_json(
                routes_glossary.add_term(book_id, request, c.session, c.principal.actor),
                GlossaryTermOut,
            )
            summary = f"Added glossary term {term['source']!r}"
        else:
            _term_of(c, book_id, term_id)
            patch = GlossaryTermPatch(**fields)
            term = rest_json(
                routes_glossary.update_term(term_id, patch, c.session), GlossaryTermOut
            )
            summary = f"Changed glossary term {term['source']!r}"
        record_action(
            c.session,
            actor=c.principal.actor,
            tool="set_glossary_term",
            summary=summary,
            book_id=book_id,
            after={"term_id": term["id"], "status": term["status"]},
        )
        return term

    return call(body)


@mcp.tool(annotations=DELETES)
def delete_glossary_term(book_id: int, term_id: int) -> dict[str, Any]:
    """Delete a term from a translated book's glossary (`book_id` from `list_books`,
    `term_id` from `get_glossary`). It cannot be undone, but paragraphs already translated
    keep their text. Returns `{"deleted": term_id}`. Same as DELETE
    /v1/glossary-terms/{id}. Logged in the Janus activity log."""

    def body(c: ToolContext) -> dict[str, Any]:
        term = _term_of(c, book_id, term_id)
        source = term.source
        routes_glossary.delete_term(term_id, c.session)
        record_action(
            c.session,
            actor=c.principal.actor,
            tool="delete_glossary_term",
            summary=f"Deleted glossary term {source!r}",
            book_id=book_id,
            before={"term_id": term_id},
        )
        return {"deleted": term_id}

    return call(body)


@mcp.tool(annotations=SETTING)
def accept_glossary_suggestions(book_id: int) -> dict[str, Any]:
    """Accept every suggested term of a translated book's glossary (`book_id` from
    `list_books`; the suggestions come from `suggest_glossary`, and `get_glossary` lists
    them): they become active, so the translation model is given them. To accept only some,
    delete the others with `delete_glossary_term` first, or accept one with
    `set_glossary_term`. Free of cost. Returns `{"accepted": n}`. Same as POST
    /v1/books/{id}/glossary/accept-all. Logged in the Janus activity log."""

    def body(c: ToolContext) -> dict[str, Any]:
        result = rest_json(routes_glossary.accept_all(book_id, c.session))
        record_action(
            c.session,
            actor=c.principal.actor,
            tool="accept_glossary_suggestions",
            summary=f"Accepted {result['accepted']} glossary suggestions",
            book_id=book_id,
            after=result,
        )
        return result

    return call(body)


@mcp.tool(annotations=ADDS)
def copy_glossary(book_id: int, from_book_id: int) -> dict[str, Any]:
    """Copy another translated book's active terms into this one's glossary (`book_id` and
    `from_book_id` from `list_books`; both must be translated books with the same language
    pair, for example the next book of a series). Terms whose source this glossary already
    has are skipped, and nothing goes past the limit of 500 terms. The copies are active.
    Free of cost. Returns `{"added": n, "skipped": n}`. Same as POST
    /v1/books/{id}/glossary/copy. Logged in the Janus activity log."""

    def body(c: ToolContext) -> dict[str, Any]:
        request = GlossaryCopyIn(from_book_id=from_book_id)
        result = rest_json(
            routes_glossary.copy_glossary(book_id, request, c.session, c.principal.actor)
        )
        record_action(
            c.session,
            actor=c.principal.actor,
            tool="copy_glossary",
            summary=f"Copied glossary terms from book {from_book_id}",
            book_id=book_id,
            after={"from_book_id": from_book_id, **result},
        )
        return result

    return call(body)


@mcp.tool(annotations=READ_ONLY)
def check_glossary(book_id: int) -> dict[str, Any]:
    """List the translated paragraphs of a book (`book_id` from `list_books`) that do not
    use an active term's target where the source paragraph has the term: `total` of them and
    up to 200 `misses`, each with the `term`, `chapter_id`, `block_id`, `source_text` and the
    paragraph's current `text`. Only finished paragraphs are checked. It is advice and never
    blocks an export; translate a paragraph again with `retranslate_block` once the term is
    right. Free of cost. Same JSON as GET /v1/books/{id}/glossary/check."""

    def body(c: ToolContext) -> dict[str, Any]:
        return rest_json(routes_glossary.check_glossary(book_id, c.session))

    return call(body)


@mcp.tool(annotations=CALLS_MODEL)
def suggest_glossary(
    book_id: int, max_cost: Decimal, callback_url: str | None = None
) -> dict[str, Any]:
    """Start a job that reads the source book and proposes glossary terms: the names and
    terms a translator must render the same way every time. This runs paid model work:
    call `estimate_job` with `type` `glossary` first and set `max_cost` (USD, more than 0,
    up to 4 decimal places) to at least its high total; the job pauses when it reaches the
    cap (`resume_job` can raise it). `book_id` from `list_books`, a book imported with
    `work` `translate`; `callback_url` (http or https) gets a POST when the job completes,
    fails or pauses. The proposals are saved as suggested terms, which have no effect until
    accepted: read them with `get_glossary`, accept with `accept_glossary_suggestions` or
    `set_glossary_term`. The job never changes the book's stage, and a book has at most one
    active job. Returns the job, as `get_job` shows it. Same as POST /v1/books/{id}/jobs
    with `type` `glossary`. Logged in the Janus activity log."""

    def body(c: ToolContext) -> dict[str, Any]:
        request = JobIn(
            type="glossary",
            max_cost=max_cost,
            **({} if callback_url is None else {"callback_url": callback_url}),
        )
        job = rest_json(
            routes_jobs.create(book_id, request, c.session, c.registry, c.principal.actor)
        )
        record_action(
            c.session,
            actor=c.principal.actor,
            tool="suggest_glossary",
            summary=f"Started glossary job {job['id']}",
            book_id=job["book_id"],
            job_id=job["id"],
        )
        return job

    return call(body)
