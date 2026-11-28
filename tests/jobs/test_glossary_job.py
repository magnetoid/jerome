"""The glossary job: it reads the source book chapter by chapter and stores the terms a
model proposes as suggestions on the translated book."""

import json
import re
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from jerome.core.books import import_book
from jerome.core.glossary import MAX_TERMS, add_suggestions, add_term, list_terms
from jerome.documents.model import PLACEHOLDER
from jerome.errors import Conflict
from jerome.jobs.estimate import estimate_glossary
from jerome.jobs.service import (
    cancel_job,
    create_glossary_job,
    create_translation_job,
    resume_job,
)
from jerome.jobs.worker import MAX_ATTEMPTS, claim_task, run_task
from jerome.models import FakeProvider, ModelRefusal, Usage, cost
from jerome.orm import Block, Book, Chapter, JobTask
from jerome.translate.glossary import ProposedTerm
from jerome.translate.terms_pass import NO_GLOSSARY_MODEL
from tests.fixtures.docx_builders import make_docx
from tests.fixtures.epub_builders import make_epub
from tests.fixtures.translation import deps_for, drain, registry_for
from tests.jobs.test_translate_job import CALL_COST, imported, job_row, usage_rows
from tests.jobs.test_translate_job import start as start_translation

_TEXT = re.compile(r"<text>(.*?)</text>", re.DOTALL)
_KNOWN = re.compile(r"<known>(.*?)</known>", re.DOTALL)
NAMES = {
    "Warden": ("Hüter", "title"),
    "Mira": ("Mira", "person"),
    "Lantern Hall": ("Laternenhalle", "place"),
}


def proposer(invented=()):
    """A reply listing each name of NAMES the request's text contains, then ``invented``
    names, which it does not."""

    def reply(kwargs):
        text = " ".join(_TEXT.findall(kwargs["user"]))
        found = [s for s in NAMES if s in text] + list(invented)
        targets = {**NAMES, **{s: (s, "term") for s in invented}}
        return {
            "terms": [
                {"source": s, "target": targets[s][0], "kind": targets[s][1], "note": ""}
                for s in found
            ]
        }

    return reply


def known_in(call) -> list[str]:
    return json.loads(_KNOWN.search(call["user"]).group(1))


def start(sf, registry, book_id, max_cost=Decimal("10")):
    with sf() as s:
        job = create_glossary_job(
            s, registry, book_id, max_cost=max_cost, callback_url=None, actor="ann"
        )
        s.commit()
        return job.id


def chapter_ids(sf, book_id):
    with sf() as s:
        stmt = select(Chapter.id).where(Chapter.book_id == book_id).order_by(Chapter.ordinal)
        return list(s.scalars(stmt))


def source_book(sf, book_id):
    with sf() as s:
        return s.get(Book, book_id).source_book_id


def blank_source(sf, book_id, index=None):
    """Leave the source chapter at ``index`` (every chapter when None) with only an inline
    object in each block: nothing a reader sees as text."""
    src = source_book(sf, book_id)
    chapters = chapter_ids(sf, src)
    wanted = chapters if index is None else [chapters[index]]
    with sf() as s:
        s.execute(update(Block).where(Block.chapter_id.in_(wanted)).values(text=PLACEHOLDER))
        s.commit()


def terms(sf, book_id):
    with sf() as s:
        rows = list_terms(s, book_id)
        s.expunge_all()
        return rows


def tasks_of(sf, job_id):
    with sf() as s:
        rows = list(s.scalars(select(JobTask).where(JobTask.job_id == job_id).order_by(JobTask.id)))
        s.expunge_all()
        return rows


class _Translator:
    """A translation service such as DeepL: it cannot answer a prompt."""

    name = "fake"
    local = False

    def translate_texts(self, texts, source_lang, target_lang, keep=()):
        raise AssertionError("not called")

    def count_tokens(self, *, model, system, user):
        return None


def test_one_task_per_chapter_whose_source_has_text(session_factory, tmp_storage, test_settings):
    data = make_epub(
        [("One", ["The Warden spoke."]), ("Two", ["Gone soon."]), ("Three", ["Mira stayed."])]
    )
    t = imported(session_factory, tmp_storage, data=data, filename="b.epub")
    blank_source(session_factory, t, 1)
    provider = FakeProvider([proposer(), proposer()])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)

    first, _, third = chapter_ids(session_factory, t)  # the translated book's chapters
    tasks = tasks_of(session_factory, job_id)
    assert [(k.kind, k.chapter_id) for k in tasks] == [("chapter", first), ("chapter", third)]
    job = job_row(session_factory, job_id)
    assert (job.type, job.passes, job.status) == ("glossary", ["glossary"], "queued")
    assert job.estimate["chapter_chunks"] == {str(first): 1, str(third): 1}

    drain(session_factory, deps_for(reg))  # the blank chapter has no task to hold the job up
    assert job_row(session_factory, job_id).status == "completed"
    assert [k.status for k in tasks_of(session_factory, job_id)] == ["done", "done"]
    assert len(provider.calls) == 2
    assert sorted(r.source for r in terms(session_factory, t)) == ["Mira", "Warden"]


def test_terms_are_stored_as_suggestions_and_the_job_completes(
    session_factory, tmp_storage, test_settings
):
    data = make_docx(["The Warden spoke to Mira.", "Mira left Lantern Hall."])
    t = imported(session_factory, tmp_storage, data=data)
    provider = FakeProvider([proposer(invented=["Gatekeeper"])])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    job = job_row(session_factory, job_id)
    assert job.status == "completed"
    rows = terms(session_factory, t)
    assert sorted((r.source, r.target, r.kind, r.status, r.origin) for r in rows) == [
        ("Lantern Hall", "Laternenhalle", "place", "suggested", "ai"),
        ("Mira", "Mira", "person", "suggested", "ai"),
        ("Warden", "Hüter", "title", "suggested", "ai"),
    ]
    assert job.stats["suggested"] == 3 and job.stats["dropped"] == 1  # Gatekeeper is made up
    usage = usage_rows(session_factory, job_id)
    assert [u.pass_name for u in usage] == ["glossary"] and len(provider.calls) == 1
    assert job.cost_actual == sum(u.cost for u in usage) == CALL_COST
    assert provider.calls[0]["model"] == "claude-opus-5-5"  # the translate pass's model


def test_later_chapters_are_told_the_known_terms(session_factory, tmp_storage, test_settings):
    data = make_epub([("One", ["The Warden spoke."]), ("Two", ["Mira stayed."])])
    t = imported(session_factory, tmp_storage, data=data, filename="b.epub")
    provider = FakeProvider([proposer(), proposer()])
    reg = registry_for(test_settings, provider)
    start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    assert len(provider.calls) == 2
    assert known_in(provider.calls[0]) == []
    assert known_in(provider.calls[1]) == ["Warden"]
    assert sorted(r.source for r in terms(session_factory, t)) == ["Mira", "Warden"]


def test_a_source_that_exists_is_left_as_it_is(session_factory, tmp_storage, test_settings):
    t = imported(session_factory, tmp_storage, data=make_docx(["The Warden spoke to Mira."]))
    with session_factory() as s:
        add_term(s, t, source="Warden", target="Wächter", actor="ann")
        s.commit()
    provider = FakeProvider([proposer()])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    by_source = {r.source: r for r in terms(session_factory, t)}
    warden = by_source["Warden"]
    assert (warden.target, warden.status, warden.origin) == ("Wächter", "active", "manual")
    assert by_source["Mira"].status == "suggested"
    assert job_row(session_factory, job_id).stats["suggested"] == 1
    assert known_in(provider.calls[0]) == ["Warden"]


def test_a_refused_chunk_is_skipped_at_once(session_factory, tmp_storage, test_settings):
    t = imported(session_factory, tmp_storage, data=make_docx(["The Warden spoke."]))
    refusal = ModelRefusal("no", usage=Usage(1000, 150), model="claude-opus-5-5", provider="fake")
    provider = FakeProvider([refusal])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    assert len(provider.calls) == 1
    (task,) = tasks_of(session_factory, job_id)
    assert (task.status, task.attempts) == ("done", 0)
    job = job_row(session_factory, job_id)
    assert job.status == "completed"
    assert job.stats["refusals"] == 1 and job.stats["suggested"] == 0
    assert [u.pass_name for u in usage_rows(session_factory, job_id)] == ["glossary"]
    assert job.cost_actual == CALL_COST  # the refusal was billed
    assert terms(session_factory, t) == []


def test_an_unusable_reply_is_retried_then_skipped(session_factory, tmp_storage, test_settings):
    t = imported(session_factory, tmp_storage, data=make_docx(["The Warden spoke."]))
    provider = FakeProvider([{"nope": 1}] * MAX_ATTEMPTS)
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    with session_factory() as s:
        task_id = claim_task(s)
    run_task(session_factory, task_id, deps_for(reg))
    (task,) = tasks_of(session_factory, job_id)
    assert (task.status, task.attempts, task.chunks_done) == ("queued", 1, 0)
    assert [u.pass_name for u in usage_rows(session_factory, job_id)] == ["glossary"]
    for _ in range(MAX_ATTEMPTS - 1):  # the task's other attempts, without waiting for backoff
        run_task(session_factory, task_id, deps_for(reg))

    assert len(provider.calls) == MAX_ATTEMPTS
    (task,) = tasks_of(session_factory, job_id)
    assert (task.status, task.attempts) == ("done", MAX_ATTEMPTS - 1)
    job = job_row(session_factory, job_id)
    assert job.status == "completed" and job.stats["unusable"] == 1
    usage = usage_rows(session_factory, job_id)
    assert [u.pass_name for u in usage] == ["glossary"] * MAX_ATTEMPTS  # every call is billed
    assert job.cost_actual == MAX_ATTEMPTS * CALL_COST
    assert terms(session_factory, t) == []


def test_cost_cap_pauses_the_job_and_resume_carries_on(session_factory, tmp_storage, test_settings):
    data = make_epub([("One", ["The Warden spoke."]), ("Two", ["Mira stayed."])])
    t = imported(session_factory, tmp_storage, data=data, filename="b.epub")
    provider = FakeProvider([proposer(), proposer()])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t, max_cost=Decimal("0.001"))
    drain(session_factory, deps_for(reg))

    job = job_row(session_factory, job_id)
    assert job.status == "paused_cost_cap" and job.cost_actual == CALL_COST
    assert len(provider.calls) == 1
    assert [r.source for r in terms(session_factory, t)] == ["Warden"]
    assert [k.status for k in tasks_of(session_factory, job_id)] == ["done", "queued"]

    with session_factory() as s:
        resume_job(s, job_id, max_cost=Decimal("10"))
        s.commit()
    drain(session_factory, deps_for(reg))
    job = job_row(session_factory, job_id)
    assert job.status == "completed" and len(provider.calls) == 2
    assert len(usage_rows(session_factory, job_id)) == 2 and job.cost_actual == 2 * CALL_COST
    assert sorted(r.source for r in terms(session_factory, t)) == ["Mira", "Warden"]


def test_estimate_glossary(session_factory, tmp_storage, test_settings):
    big = " ".join(["word"] * 3500)  # two of these do not fit one 6,000-word chunk
    data = make_epub([("One", [big, big, big]), ("Two", ["The Warden spoke."])])
    t = imported(session_factory, tmp_storage, data=data, filename="b.epub")
    reg = registry_for(test_settings, FakeProvider([], token_count=1000))
    with session_factory() as s:
        est = estimate_glossary(s, reg, t)

    first, second = chapter_ids(session_factory, t)
    price = reg.price("claude-opus-5-5")
    assert est.chapter_chunks == {first: 3, second: 1} and est.chunks == 4
    assert list(est.per_pass) == ["glossary"] and est.total == est.per_pass["glossary"]
    assert est.per_pass["glossary"].high == 4 * cost(price, Usage(1000, 4000))
    cached = cost(price, Usage(0, 600, cache_read_tokens=1000))  # the system part is cached
    assert est.per_pass["glossary"].low == cost(price, Usage(1000, 600)) + 3 * cached


def test_create_glossary_job_guards(session_factory, tmp_storage, test_settings):
    t = imported(session_factory, tmp_storage, data=make_docx(["The Warden spoke."]))
    reg = registry_for(test_settings, FakeProvider([]))
    with session_factory() as s:
        proofread_only = import_book(
            s, tmp_storage, filename="p.docx", data=make_docx(["Hi."]), variant="en-GB"
        ).id
        s.commit()
    local = imported(session_factory, tmp_storage, local_only=True)
    blank = imported(session_factory, tmp_storage, data=make_docx(["Gone."]))
    blank_source(session_factory, blank)

    def create(s, registry, book_id):
        return create_glossary_job(
            s, registry, book_id, max_cost=Decimal(1), callback_url=None, actor="a"
        )

    service = registry_for(test_settings, _Translator())  # and no ai pass
    with session_factory() as s:
        with pytest.raises(Conflict, match="is not a translation project"):
            create(s, reg, proofread_only)
        with pytest.raises(Conflict, match="work on book"):
            create(s, reg, source_book(session_factory, t))
        with pytest.raises(Conflict, match=NO_GLOSSARY_MODEL):
            create(s, service, t)
        with pytest.raises(Conflict, match=NO_GLOSSARY_MODEL):  # the model is not local
            create(s, reg, local)
        with pytest.raises(Conflict, match="no source text"):
            create(s, reg, blank)

    translation = start_translation(session_factory, reg, t)
    with session_factory() as s:
        with pytest.raises(Conflict, match="already has an active job"):
            create(s, reg, t)
        cancel_job(s, translation)
        s.commit()
    start(session_factory, reg, t)
    with session_factory() as s:
        with pytest.raises(Conflict, match="already has an active job"):
            create_translation_job(s, reg, t, max_cost=Decimal(1), callback_url=None, actor="a")


def test_the_limit_stops_storing(session_factory, tmp_storage, test_settings):
    text = "The Warden spoke to Mira in Lantern Hall."
    t = imported(session_factory, tmp_storage, data=make_docx([text]))
    with session_factory() as s:
        filler = [ProposedTerm(f"Term {i}", f"Begriff {i}", "term", None) for i in range(499)]
        assert add_suggestions(s, t, filler, actor="a") == 499
        s.commit()
    provider = FakeProvider([proposer()])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    sources = {r.source for r in terms(session_factory, t)}
    assert len(sources) == 500 and sources - {f"Term {i}" for i in range(499)} == {"Warden"}
    job = job_row(session_factory, job_id)
    assert job.status == "completed" and job.stats["suggested"] == 1


def fill(sf, book_id, n):
    """Give the book ``n`` suggested filler terms."""
    with sf() as s:
        filler = [ProposedTerm(f"Term {i}", f"Begriff {i}", "term", None) for i in range(n)]
        assert add_suggestions(s, book_id, filler, actor="a") == n
        s.commit()


def test_a_full_glossary_buys_no_more_calls(session_factory, tmp_storage, test_settings):
    data = make_epub(
        [("One", ["The Warden spoke."]), ("Two", ["Mira stayed."]), ("Three", ["Lantern Hall."])]
    )
    t = imported(session_factory, tmp_storage, data=data, filename="b.epub")
    fill(session_factory, t, MAX_TERMS - 1)
    provider = FakeProvider([proposer(), proposer(), proposer()])
    reg = registry_for(test_settings, provider)
    job_id = start(session_factory, reg, t)
    drain(session_factory, deps_for(reg))

    assert len(provider.calls) == 1  # chapter One fills the glossary; Two and Three are skipped
    job = job_row(session_factory, job_id)
    assert job.status == "completed"
    assert job.stats["suggested"] == 1 and job.stats["skipped_full"] == 2
    assert [k.status for k in tasks_of(session_factory, job_id)] == ["done"] * 3
    usage = usage_rows(session_factory, job_id)
    assert [u.pass_name for u in usage] == ["glossary"]
    assert job.cost_actual == CALL_COST  # the skipped chunks billed nothing


def test_no_job_on_a_full_glossary(session_factory, tmp_storage, test_settings):
    t = imported(session_factory, tmp_storage, data=make_docx(["The Warden spoke."]))
    fill(session_factory, t, MAX_TERMS)
    reg = registry_for(test_settings, FakeProvider([]))
    with session_factory() as s:
        with pytest.raises(Conflict, match="already holds 500 terms, the most a book can have"):
            create_glossary_job(s, reg, t, max_cost=Decimal(1), callback_url=None, actor="a")
