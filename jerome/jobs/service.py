from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from jerome.core.books import ensure_imported, get_book
from jerome.core.glossary import MAX_TERMS, has_room, translation_book
from jerome.core.translation import ensure_not_source
from jerome.errors import Conflict, NotFound
from jerome.jobs.estimate import (
    ALL_PASSES,
    PassName,
    estimate_glossary,
    estimate_job,
    estimate_translation,
    glossary_chapter_ids,
    included_chapter_ids,
    pending_chapter_ids,
)
from jerome.models import Registry
from jerome.orm import ACTIVE_JOB_STATUSES, Block, Book, Job, JobTask
from jerome.publish.build import PublishFormat, check_publishable

RESUMABLE = ("cancelled", "failed", "paused_cost_cap")


def get_job(session: Session, job_id: int) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise NotFound(f"job {job_id}")
    return job


def _lock_job(session: Session, job_id: int) -> Job:
    """The job row, locked and refreshed, so status changes serialize with the worker."""
    stmt = select(Job).where(Job.id == job_id).with_for_update()
    job = session.scalars(stmt.execution_options(populate_existing=True)).one_or_none()
    if job is None:
        raise NotFound(f"job {job_id}")
    return job


def _already_active(book_id: int, what: str = "an active proofreading job") -> Conflict:
    return Conflict(f"book {book_id} already has {what}")


_ACTIVE_WHAT = {
    "proofread": "an active proofreading job",
    "translate": "an active job",
    "publish": "an active job making a finished file",
    "glossary": "an active job",
}


def _active_conflict(session: Session, book_id: int, *, exclude: int | None = None):
    """The Conflict for the book's one active job slot, naming the job that holds it."""
    stmt = select(Job.type).where(Job.book_id == book_id, Job.status.in_(ACTIVE_JOB_STATUSES))
    if exclude is not None:
        stmt = stmt.where(Job.id != exclude)
    kind = session.scalars(stmt).first()
    return (
        None if kind is None else _already_active(book_id, _ACTIVE_WHAT.get(kind, "an active job"))
    )


def create_job(
    session: Session,
    registry: Registry,
    book_id: int,
    *,
    passes: Sequence[PassName] = ALL_PASSES,
    chapter_ids: Sequence[int] | None = None,
    max_cost: Decimal,
    callback_url: str | None,
    actor: str,
) -> Job:
    ensure_not_source(session, book_id)
    book = get_book(session, book_id)
    ensure_imported(book)
    if book.work == "translate" and _has_pending(session, book_id):
        raise Conflict("translate the book before proofreading it")
    if (conflict := _active_conflict(session, book_id)) is not None:
        raise conflict
    included = included_chapter_ids(session, book_id, chapter_ids)
    if not included:  # no task to claim: the job would sit queued and hold the book's slot
        raise Conflict(f"book {book_id} has no chapters to proofread in this job")
    estimate = estimate_job(session, registry, book_id, passes=passes, chapter_ids=chapter_ids)
    job = Job(
        book_id=book_id,
        type="proofread",
        status="queued",
        passes=list(passes),
        chapter_ids=None if chapter_ids is None else list(chapter_ids),
        max_cost=max_cost,
        estimate=estimate.to_json(),
        callback_url=callback_url,
        created_by=actor,
    )
    for chapter_id in included:
        job.tasks.append(JobTask(kind="chapter", chapter_id=chapter_id))
    if "consistency" in passes:
        job.tasks.append(JobTask(kind="consistency"))
    return _add(session, job)


def _add(session: Session, job: Job) -> Job:
    try:
        with session.begin_nested():
            session.add(job)
    except IntegrityError as exc:  # lost a race for the one-active-job slot
        what = "an active proofreading job" if job.type == "proofread" else "an active job"
        raise _already_active(job.book_id, what) from exc
    session.refresh(job)
    return job


def _has_pending(session: Session, book_id: int) -> bool:
    stmt = select(Block.id).where(Block.book_id == book_id, Block.translation_status == "pending")
    return session.scalars(stmt.limit(1)).first() is not None


def create_translation_job(
    session: Session,
    registry: Registry,
    book_id: int,
    *,
    max_cost: Decimal,
    callback_url: str | None,
    actor: str,
) -> Job:
    """A job that translates every pending block, one task per chapter that has any."""
    ensure_not_source(session, book_id)
    book = get_book(session, book_id)
    ensure_imported(book)
    if book.work != "translate":
        raise Conflict(f"book {book_id} is not a translation project")
    chapters = pending_chapter_ids(session, book_id)
    if not chapters:
        raise Conflict(f"book {book_id} has nothing left to translate")
    if (conflict := _active_conflict(session, book_id)) is not None:
        raise conflict
    estimate = estimate_translation(session, registry, book_id)
    job = Job(
        book_id=book_id,
        type="translate",
        status="queued",
        passes=["translate"],
        chapter_ids=None,
        max_cost=max_cost,
        estimate=estimate.to_json(),
        callback_url=callback_url,
        created_by=actor,
    )
    for chapter_id in chapters:
        job.tasks.append(JobTask(kind="chapter", chapter_id=chapter_id))
    return _add(session, job)


def create_glossary_job(
    session: Session,
    registry: Registry,
    book_id: int,
    *,
    max_cost: Decimal,
    callback_url: str | None,
    actor: str,
) -> Job:
    """A job that proposes glossary terms from the source book, one task per chapter whose
    source chapter has text. It holds the book's one active job slot but never changes the
    project's stage."""
    book = translation_book(session, book_id)
    ensure_imported(book)
    chapters = glossary_chapter_ids(session, book_id)
    if not chapters:
        raise Conflict(f"book {book_id} has no source text to find glossary terms in")
    if not has_room(session, book_id):
        raise Conflict(f"the glossary already holds {MAX_TERMS} terms, the most a book can have")
    if (conflict := _active_conflict(session, book_id)) is not None:
        raise conflict
    estimate = estimate_glossary(session, registry, book_id)
    job = Job(
        book_id=book_id,
        type="glossary",
        status="queued",
        passes=["glossary"],
        chapter_ids=None,
        max_cost=max_cost,
        estimate=estimate.to_json(),
        callback_url=callback_url,
        created_by=actor,
    )
    for chapter_id in chapters:
        job.tasks.append(JobTask(kind="chapter", chapter_id=chapter_id))
    return _add(session, job)


def create_publish_job(
    session: Session,
    book_id: int,
    *,
    fmt: PublishFormat,
    callback_url: str | None,
    actor: str,
) -> Job:
    """A job that makes one finished file (``fmt``). It costs no model money."""
    check_publishable(session, book_id)
    if (conflict := _active_conflict(session, book_id)) is not None:
        raise conflict
    job = Job(
        book_id=book_id,
        type="publish",
        status="queued",
        passes=[fmt],
        chapter_ids=None,
        max_cost=Decimal(0),
        estimate=None,
        callback_url=callback_url,
        created_by=actor,
    )
    job.tasks.append(JobTask(kind="publish"))
    return _add(session, job)


def cancel_job(session: Session, job_id: int) -> Job:
    job = _lock_job(session, job_id)
    if job.status not in ACTIVE_JOB_STATUSES:
        raise Conflict(f"job {job_id} is {job.status} and cannot be cancelled")
    job.status = "cancelled"
    job.finished_at = datetime.now(UTC)
    if job.type == "import":  # the book is not ready, and nothing is making it so
        book = session.get(Book, job.book_id)
        book.import_status = "failed"
        book.import_error = "The import was cancelled"
    session.flush()
    return job


def resume_job(session: Session, job_id: int, *, max_cost: Decimal | None = None) -> Job:
    job = _lock_job(session, job_id)
    if job.status == "running":
        raise Conflict(
            "job is running; if no worker is processing it (e.g. after a crash), "
            "cancel it first, then resume"
        )
    if job.status not in RESUMABLE:
        raise Conflict(f"job {job_id} is {job.status} and cannot be resumed")
    if (conflict := _active_conflict(session, job.book_id, exclude=job.id)) is not None:
        raise conflict
    tasks = session.scalars(
        select(JobTask)
        .where(JobTask.job_id == job.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    pending = 0
    for task in tasks:
        if task.status != "done":  # queued, failed, or left running by a cancelled job's worker
            task.status = "queued"
            task.attempts = 0
            task.not_before = None
            task.error = None
            pending += 1
    if max_cost is not None:
        job.max_cost = max_cost
    if pending:
        job.status = "queued"
        job.finished_at = None
        if job.type == "import":  # the book is being imported again
            book = session.get(Book, job.book_id)
            book.import_status = "importing"
            book.import_error = None
    else:  # e.g. cancelled while its last chunk was in flight: nothing is left to claim
        job.status = "completed"
        job.finished_at = datetime.now(UTC)
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        raise _already_active(job.book_id) from exc
    session.refresh(job)
    return job


def _import_job(session: Session, book_id: int) -> Job:
    """The book's latest import job, locked."""
    job_id = session.scalar(
        select(Job.id)
        .where(Job.book_id == book_id, Job.type == "import")
        .order_by(Job.id.desc())
        .limit(1)
    )
    if job_id is None:
        raise NotFound(f"import job of book {book_id}")
    return _lock_job(session, job_id)


def _answer_estimate(session: Session, book_id: int, **changes) -> Job:
    """Clear the import's ``awaiting_estimate`` with ``changes`` made to the job; a job
    paused at its cost cap is resumed, one still reading its free pages runs on. An import
    paused at its cap after the confirm (older jobs could be) is answered the same way."""
    job = _import_job(session, book_id)
    if not (job.stats or {}).get("awaiting_estimate") and job.status != "paused_cost_cap":
        raise Conflict(f"the import of book {book_id} is not waiting for a cost confirmation")
    job.stats = {**job.stats, "awaiting_estimate": False}
    max_cost = changes.pop("max_cost", None)
    for name, value in changes.items():
        setattr(job, name, value)
    if job.status in ("queued", "running"):
        if max_cost is not None:
            job.max_cost = max_cost
        session.flush()
        return job
    session.flush()  # resume_job reloads the job row
    return resume_job(session, job.id, max_cost=max_cost)


def confirm_import(session: Session, book_id: int, max_cost: Decimal) -> Job:
    """The owner accepts the AI OCR estimate: pages are read by the AI up to ``max_cost``."""
    return _answer_estimate(session, book_id, max_cost=max_cost)


def use_tesseract(session: Session, book_id: int) -> Job:
    """The owner turns the AI OCR estimate down: Tesseract reads the scanned pages."""
    return _answer_estimate(session, book_id, passes=["tesseract"])
