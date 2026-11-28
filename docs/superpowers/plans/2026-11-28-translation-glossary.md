# Translation Glossary Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A translation project gets a glossary of source term → translation pairs that the AI can propose, the owner approves, the translation model follows, and a check reports where it was not followed.

**Architecture:** A `glossary_terms` table per translated book with a `suggested`/`active` status. Active terms ride in the cached system text of every translation call. A new `glossary` job type reads the source book chapter by chapter and stores proposals as suggestions. A check computed on read compares source and current translated text with one shared matching function. The web gets a Glossary tab on translation projects.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy, Alembic, Postgres, the existing job worker and model registry; React 19, TanStack Query, Tailwind 4, vitest.

**Spec:** `docs/superpowers/specs/2026-11-28-translation-glossary-design.md`

## Global Constraints

- A suggested term never reaches a model. Only `status = "active"` rows are sent.
- With no active term, the translation system text is byte for byte what it is today. The two translate prompt templates are not edited.
- The glossary is part of the cached system part, identical for every chunk of a job.
- Limits: `source` and `target` 1–200 characters after normalising (trim, inner whitespace runs → one space); `note` up to 500; at most 500 terms per book in both statuses together.
- `kind` is one of `person`, `place`, `organisation`, `title`, `term` (default `term`); `status` is `suggested` or `active`; `origin` is `manual`, `ai` or `copied`.
- Every glossary call on a book that is not `work = "translate"` raises `Conflict("book N is not a translation project")`; a source book is refused through `ensure_not_source`.
- A `glossary` job never changes a project's stage. It holds the book's one active job slot.
- Usage of the proposal job is recorded with pass name `glossary`. No paid run without `max_cost`.
- A translation service (a provider with `translate_texts`) is called exactly as today.
- The check never blocks export, proofreading or translation.
- Errors: `NotFound` → 404, `Conflict` → 409, `InvalidChangeError` → the existing invalid-change status.
- Repo rules: the repo is public. Commit no book files and no generated files. Tests use only `tests/fixtures/public/` and the test builders. Product model names are not changed.
- Python tests: `JEROME_TEST_DATABASE_URL=postgresql+psycopg://jerome:jerome@localhost:5432/jerome_test uv run pytest -q -p no:cacheprovider <files>`. Web tests, from `web/`: `npx vitest run --testTimeout=30000 <files>`, `npx tsc -p tsconfig.app.json --noEmit`.
- Every commit message ends with `Co-Authored-By: Claude Fable 5.2 <noreply@anthropic.com>`.

## Review Focus

1. A term with regex metacharacters or punctuation (`Dr. No`, `C++`, `St. John's`) must match literally and never raise.
2. Two proposal tasks finishing at once must not exceed 500 terms or insert a duplicate source (the insert is `ON CONFLICT DO NOTHING`, the limit is checked in the same locked write).
3. A glossary job paused at its cost cap must not turn the project into "Needs attention", and Start translation must be visibly disabled rather than answer 409.
4. Editing a term's `source` to one that exists answers 409 and leaves both rows as they were.
5. A book whose source has chapters with no text (front matter images only) gets no task for them and still completes.

---

### Task 1: Terms table, matching and term operations

**Files:**
- Create: `migrations/versions/0015_glossary.py`
- Modify: `jerome/orm.py` (new `GlossaryTerm`, constants `GLOSSARY_KINDS`, `GLOSSARY_STATUSES`, `GLOSSARY_ORIGINS`)
- Create: `jerome/translate/glossary.py` (pure functions, no database)
- Create: `jerome/core/glossary.py`
- Test: `tests/translate/test_glossary_match.py`, `tests/core/test_glossary.py`

**Interfaces:**
- Produces, in `jerome/translate/glossary.py`:
  - `@dataclass(frozen=True) class GlossaryEntry: source: str; target: str; note: str | None = None`
  - `normalise(text: str) -> str`
  - `plain(text: str) -> str` — the text with `PLACEHOLDER` (`jerome.documents.model`) removed
  - `occurs(term: str, text: str, *, side: Literal["source", "target"]) -> bool`
  - `matching_blocks(term: str, texts: Sequence[str], lowered: LoweredTexts, *, side) -> list[int]` — indexes into `texts`
  - `class LoweredTexts` built once per book by `LoweredTexts.of(texts)`: the lowercased texts joined with `"\n"` and each text's start offset
- Produces, in `jerome/core/glossary.py`:
  - `MAX_TERMS = 500`
  - `translation_book(session, book_id) -> Book`
  - `list_terms(session, book_id) -> list[GlossaryTerm]` — suggested first, then active, each by `source`, `id`
  - `active_entries(session, book_id) -> tuple[GlossaryEntry, ...]` — by `source`, `id`; `()` for any book without terms, including a proofread-only book (no raise)
  - `occurrences(session, book_id, terms: Sequence[GlossaryTerm]) -> dict[int, int]` — term id → number of source-book blocks that match
  - `add_term(session, book_id, *, source, target, note=None, kind="term", actor, origin="manual") -> GlossaryTerm`
  - `update_term(session, term_id, **changes) -> GlossaryTerm` — keys among `source`, `target`, `note`, `kind`, `status`; a key that is absent is left alone; `note=None` clears it
  - `delete_term(session, term_id) -> None`
  - `accept_all(session, book_id) -> int`
  - `copy_terms(session, book_id, from_book_id, *, actor) -> tuple[int, int]` — (added, skipped)
  - `add_suggestions(session, book_id, terms: Sequence[ProposedTerm], *, actor) -> int` — rows inserted; `ProposedTerm` is `@dataclass(frozen=True)` with `source, target, kind, note` and lives in `jerome/translate/glossary.py`

- [ ] **Step 1: Write the failing matching tests** in `tests/translate/test_glossary_match.py`

```python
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
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run pytest -q -p no:cacheprovider tests/translate/test_glossary_match.py`
Expected: an import error for `jerome.translate.glossary`.

- [ ] **Step 3: Implement `jerome/translate/glossary.py`**

The pattern for a term: `(?<!\w)` + the term's whitespace-separated words, each `re.escape`d, joined by `\s+`, then `\w{0,3}(?!\w)`. Flags: `re.IGNORECASE` on the target side always, on the source side only when the term has no uppercase letter. Compile through an `lru_cache`. `occurs` runs the pattern on `plain(text)`.

`matching_blocks` must not run the pattern over the whole book: find candidates with `str.find` of `term.lower()`'s first word in `lowered.joined`, map each hit to its block with `bisect` on the start offsets, then confirm each distinct candidate block with `occurs` on the original text. `LoweredTexts.of` lowercases `plain(text)` per text.

- [ ] **Step 4: Run the matching tests and see them pass**

Run: same command. Expected: all pass.

- [ ] **Step 5: Write the failing term tests** in `tests/core/test_glossary.py`

Build translated books with `import_for_translation` (as `tests/jobs/test_translate_job.py::imported` does) from `make_docx([...])`. Tests, each asserting what its name says:

- `test_add_term_is_active_and_normalised` — `add_term(source="  Grey  Order ", target=" Grauer Orden")` stores `"Grey Order"`, `"Grauer Orden"`, status `active`, origin `manual`, kind `term`.
- `test_duplicate_source_is_a_conflict` — second `add_term` with the same normalised source raises `Conflict`.
- `test_lengths_and_kind_are_checked` — empty source, 201-character target, 501-character note and `kind="animal"` each raise `InvalidChangeError`.
- `test_limit_of_500_terms` — with 500 rows, `add_term` raises `Conflict` whose message contains `500`.
- `test_update_changes_only_the_given_fields` — `update_term(id, target="X")` leaves source and note; `update_term(id, note=None)` clears the note.
- `test_update_to_an_existing_source_is_a_conflict_and_changes_nothing`
- `test_accept_makes_a_suggestion_active_and_nothing_goes_back` — `update_term(id, status="active")` works; `status="suggested"` raises `InvalidChangeError`.
- `test_delete_term` — and `NotFound` for an unknown id.
- `test_accept_all_returns_the_count`
- `test_list_puts_suggestions_first_then_by_source`
- `test_active_entries_leaves_out_suggestions_and_sorts` — returns `GlossaryEntry` tuples; `()` for a proofread-only book.
- `test_occurrences_counts_source_blocks` — a source with the term in two of three paragraphs gives 2; a term not present gives 0.
- `test_add_suggestions_skips_existing_sources_and_stops_at_the_limit` — returns the number inserted; rows are `suggested`, origin `ai`.
- `test_copy_takes_active_terms_of_the_same_language_pair` — from an en-GB→de-DE book into an en-US→de-AT book: active terms copied as `active`/`copied`, a suggested one not, an existing source skipped; returns `(added, skipped)`.
- `test_copy_from_another_pair_or_from_itself_is_a_conflict`
- `test_glossary_is_refused_on_other_books` — `add_term` and `list_terms` on a proofread-only book and on a source book raise `Conflict`.
- `test_terms_go_with_their_book` — deleting the book deletes its terms.

- [ ] **Step 6: Run them and see them fail**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider tests/core/test_glossary.py`
Expected: import error for `jerome.core.glossary`.

- [ ] **Step 7: Add `GlossaryTerm` to `jerome/orm.py` and write migration `0015_glossary.py`**

Table `glossary_terms`: columns as the spec's Data table; `book_id` FK `ON DELETE CASCADE`; unique constraint `uq_glossary_terms_book_source` on (`book_id`, `source`); check constraints on `kind`, `status`, `origin` built like the other vocab checks in `orm.py`; `created_at`/`updated_at` with `server_default=func.now()`, `updated_at` also `onupdate`. `down_revision` is `0014`'s revision id.

- [ ] **Step 8: Implement `jerome/core/glossary.py`**

Lock the book row (`SELECT … FOR UPDATE`) in every function that inserts, so the limit check and the insert are one step. `add_suggestions` uses `insert(GlossaryTerm).on_conflict_do_nothing(index_elements=["book_id", "source"])` one row at a time and stops when the count reaches `MAX_TERMS`. `occurrences` loads the source book's block texts once, builds `LoweredTexts`, and calls `matching_blocks` per term.

- [ ] **Step 9: Run the term tests and the schema tests and see them pass**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider tests/core/test_glossary.py tests/translate/test_glossary_match.py tests/test_schema.py`
Expected: all pass.

- [ ] **Step 10: Commit**

```bash
git add migrations/versions/0015_glossary.py jerome/orm.py jerome/translate/glossary.py jerome/core/glossary.py tests/translate/test_glossary_match.py tests/core/test_glossary.py
git commit -m "feat: glossary terms per translated book, with matching"
```

---

### Task 2: The glossary in every translation call

**Files:**
- Modify: `jerome/translate/pass_.py`, `jerome/jobs/worker.py`, `jerome/jobs/estimate.py`, `jerome/core/translation.py`
- Test: `tests/translate/test_pass.py`, `tests/jobs/test_translate_job.py`

**Interfaces:**
- Consumes: `GlossaryEntry`, `active_entries` (Task 1).
- Produces:
  - `build_translate_request(source, target, chunk, context, glossary: Sequence[GlossaryEntry] = ()) -> tuple[list[SystemPart], str]`
  - `run_translate_pass(chunk, source, target, context, provider, model, effort, glossary: Sequence[GlossaryEntry] = ()) -> TranslatePassResult`
  - `_Plan.glossary: tuple[GlossaryEntry, ...] = ()` in the worker

- [ ] **Step 1: Write the failing prompt tests** in `tests/translate/test_pass.py`

```python
EN = StyleSheet("en-GB", "‘’“”", {}, ["Ilse"])
DE = StyleSheet("de-DE", "„“‚‘", {}, [])
ITEM = TranslateItem(1, "k", "The Warden spoke.", [])
TERMS = (GlossaryEntry("Warden", "Hüter", "the office, not a jailer"), GlossaryEntry("Marrow Keep", "Markfeste"))


def system_text(glossary=()):
    system, _ = build_translate_request(EN, DE, TranslateChunk([ITEM]), [], glossary)
    return system[0].text


def test_no_glossary_leaves_the_system_text_as_it_was():
    text = system_text()
    assert "lossary" not in text and "Glossar" not in text
    assert text.endswith('untranslated):\n["Ilse"]\n')


def test_glossary_follows_the_ignore_list_sorted_as_given():
    text = system_text(TERMS)
    assert text.startswith(system_text().rstrip("\n"))
    tail = text[len(system_text().rstrip("\n")):]
    assert "the glossary wins" in tail
    assert tail.rstrip().endswith(
        '[{"source": "Warden", "target": "Hüter", "note": "the office, not a jailer"}, '
        '{"source": "Marrow Keep", "target": "Markfeste"}]'
    )


def test_glossary_instruction_is_in_the_source_language():
    system, _ = build_translate_request(DE, EN, TranslateChunk([ITEM]), [], TERMS)
    assert "Glossar:" in system[0].text and "Glossary:" not in system[0].text
    assert "gilt das Glossar" in system[0].text


def test_system_text_is_the_same_for_every_chunk_and_stays_cached():
    one, _ = build_translate_request(EN, DE, TranslateChunk([ITEM]), [], TERMS)
    other, _ = build_translate_request(EN, DE, TranslateChunk([TranslateItem(2, "k2", "Other.", [])]), [("a", "b")], TERMS)
    assert one[0].text == other[0].text and one[0].cache is True


def test_a_translation_service_is_called_without_the_glossary():
    # a provider with translate_texts records its arguments; run_translate_pass(..., glossary=TERMS)
    # must call translate_texts with exactly the four arguments it gets today
```

Write the last one with the fake translation service the file already uses for DeepL-style providers.

- [ ] **Step 2: Run and see them fail**

Run: `uv run pytest -q -p no:cacheprovider tests/translate/test_pass.py`
Expected: `TypeError` for the extra argument, and the import of `GlossaryEntry`.

- [ ] **Step 3: Implement in `jerome/translate/pass_.py`**

`_instructions(source, target, glossary=())` appends, only when `glossary` is not empty, a blank line, the instruction and the JSON list (`json.dumps(..., ensure_ascii=False)`, `note` omitted when empty). The caller's order is kept (it is already sorted). The instructions:

- English source: `Glossary: the list below gives the agreed translation of names and terms. Whenever a source term appears, use its translation, inflected as the grammar of the target sentence requires. A note says when the term applies. Never use another translation for a listed term. Where the glossary and the ignore list disagree about a word, the glossary wins.`
- German source: `Glossar: Die folgende Liste gibt die vereinbarte Übersetzung von Namen und Begriffen an. Wo immer ein Ausgangsbegriff vorkommt, ist seine Übersetzung zu verwenden, gebeugt, wie es die Grammatik des Zielsatzes verlangt. Eine Anmerkung sagt, wann der Begriff gilt. Für einen aufgeführten Begriff nie eine andere Übersetzung verwenden. Wo Glossar und Ignorierliste einander widersprechen, gilt das Glossar.`

Thread `glossary` through `run_translate_pass` and `_model_translate`; `_machine_translate` does not take it.

- [ ] **Step 4: Run and see them pass**; the file's existing tests must pass unchanged.

- [ ] **Step 5: Write the failing job tests** in `tests/jobs/test_translate_job.py`

- `test_translate_job_sends_the_active_glossary_and_no_suggestion` — a book with one active and one suggested term; drain the job with a `FakeProvider` whose reply callable records `kwargs["system"]`; every call's system text contains the active source term and never the suggested one.
- `test_translate_again_sends_the_glossary` — `retranslate_block` after adding a term: the recorded system text contains it.
- `test_translation_estimate_counts_the_glossary` — with a provider whose `count_tokens` records its `system` argument, `estimate_translation` passes a system text containing the term.

- [ ] **Step 6: Run and see them fail** (the term is not in the system text).

- [ ] **Step 7: Implement**

`worker._start`: for a translate chapter task set `plan.glossary = active_entries(s, job.book_id)`; `_translate_calls` passes `plan.glossary` to `run_translate_pass`. `estimate_translation` reads `active_entries` once and passes it to `build_translate_request`. `retranslate_block` reads it once and passes it.

- [ ] **Step 8: Run the translate suites and see them pass**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider tests/translate tests/jobs/test_translate_job.py tests/jobs/test_translate_titles.py tests/test_translation_end_to_end.py`
Expected: all pass.

- [ ] **Step 9: Commit** — `feat: the translation model gets the book's glossary`

---

### Task 3: The check after translating

**Files:**
- Modify: `jerome/core/glossary.py`
- Test: `tests/core/test_glossary_check.py`

**Interfaces:**
- Consumes: `matching_blocks`, `occurs`, `LoweredTexts` (Task 1); `text_with_changes` from `jerome.core.suggestions`.
- Produces: `check(session, book_id, *, limit: int = 200) -> dict` returning
  `{"total": int, "misses": [{"term": {"id", "source", "target"}, "chapter_id", "block_id", "source_text", "text"}]}`, misses in book order (chapter ordinal, block ordinal), then by term `source`; `text` is the block's current text.

- [ ] **Step 1: Write the failing tests**

Set translations directly on the translated book's blocks (`block.text = …; block.translation_status = "done"`), as the translate job would.

- `test_a_paragraph_that_uses_another_wording_is_a_miss` — source "The Warden spoke.", translation "Der Wächter sprach.", term Warden → Hüter: one miss with both texts and the ids.
- `test_an_inflected_form_is_a_hit` — translation "die Worte des Hüters": no miss.
- `test_only_done_paragraphs_are_checked` — the same miss on blocks with status `pending`, `flagged` and `kept` is not reported.
- `test_suggested_terms_are_not_checked`
- `test_a_term_kept_as_written_is_checked_too` — term Ilse → Ilse, translation without "Ilse": a miss.
- `test_a_paragraph_fixed_in_proofreading_is_no_longer_a_miss` — add an accepted `Suggestion` on the translated block that replaces "Wächter" with "Hüter" (build it as `tests/core/test_suggestions.py` builds accepted suggestions): no miss; with the suggestion still open: a miss whose `text` is the unchanged text.
- `test_misses_come_in_book_order_and_stop_at_the_limit` — three misses, `check(..., limit=2)` gives `total == 3` and the first two.
- `test_check_is_refused_on_a_book_that_is_not_a_translation`

- [ ] **Step 2: Run and see them fail** — `AttributeError: check`.

- [ ] **Step 3: Implement `check`**

Load the translated book's `done` blocks with their `source_block_id`, chapter ordinal and ordinal, and the source texts by id, in one query each. For each active term find the source blocks with `matching_blocks`; for those, compute the current text (suggestions of the candidate blocks loaded in one query, `text_with_changes`) and keep the block when `occurs(term.target, current, side="target")` is false. Sort, count, cut to `limit`.

- [ ] **Step 4: Run and see them pass.**

- [ ] **Step 5: Commit** — `feat: check which translated paragraphs do not use the glossary`

---

### Task 4: The AI proposal job

**Files:**
- Create: `jerome/translate/prompts/glossary_en_de.md`, `jerome/translate/prompts/glossary_de_en.md`, `jerome/translate/terms_pass.py`
- Modify: `jerome/jobs/estimate.py`, `jerome/jobs/service.py`, `jerome/jobs/worker.py`, `jerome/core/projects.py`
- Test: `tests/translate/test_terms_pass.py`, `tests/jobs/test_glossary_job.py`, `tests/core/test_projects.py`

**Interfaces:**
- Consumes: `ProposedTerm`, `occurs`, `normalise`, `add_suggestions`, `list_terms` (Task 1).
- Produces, in `jerome/translate/terms_pass.py`:
  - `TERMS_SCHEMA: dict` — `{"terms": [{"source", "target", "kind", "note"}]}`, all four required, `additionalProperties: false`, `kind` an enum of the five kinds
  - `chunk_texts(texts: Sequence[str], target_words: int = 6000) -> list[list[str]]`
  - `build_terms_request(source: StyleSheet, target: StyleSheet, texts: Sequence[str], known: Sequence[str]) -> tuple[list[SystemPart], str]`
  - `@dataclass class TermsPassResult: terms: list[ProposedTerm]; dropped: int; result: CompletionResult`
  - `run_terms_pass(texts, source, target, known, provider, model, effort) -> TermsPassResult`
  - `terms_model(registry: Registry, *, local_only: bool) -> tuple[Provider, <the pass config Registry.for_pass returns>, str] | None` — the third item is the pass whose settings chose the model (`"translate"` or `"ai"`)
  - `NO_GLOSSARY_MODEL = "no model is set up to suggest glossary terms"`
- Produces, in `jerome/jobs/estimate.py`: `glossary_chapter_ids(session, book_id) -> list[int]`, `glossary_chunks(session, book_id, chapter_id) -> list[list[str]]`, `estimate_glossary(session, registry, book_id) -> Estimate`
- Produces, in `jerome/jobs/service.py`: `create_glossary_job(session, registry, book_id, *, max_cost, callback_url, actor) -> Job`
- Produces, in `list_projects`: `active_job` gains `"type"`.

- [ ] **Step 1: Write the failing pass tests** in `tests/translate/test_terms_pass.py`

- `test_chunk_texts_groups_whole_paragraphs` — two 3500-word texts give two chunks; three 1000-word texts give one.
- `test_request_carries_the_known_terms_and_the_text` — the user text has the known sources as a JSON list inside `<known>…</known>` and each paragraph inside `<text>…</text>`, escaped with `escape_text`; the system part is cached and names both variants.
- `test_terms_are_normalised_and_checked` — a reply with one good term, one whose `source` is not in the texts, one with `kind` `"animal"`, one with an empty target and one with a 201-character source gives `terms == [the good one]`, `dropped == 4`.
- `test_a_term_is_found_by_the_matching_rule` — a reply with source `warden` for a text containing `Warden` is kept.
- `test_a_reply_without_a_terms_list_is_unusable` — raises `ModelOutputError` carrying the usage.
- `test_terms_model_prefers_the_translate_model_and_falls_back_to_ai` — a registry whose translate pass is a provider with `translate_texts` gives the `ai` pass's provider and `"ai"`; an LLM translate pass gives `"translate"`; with neither, `None`.

- [ ] **Step 2: Run and see them fail** — import error.

- [ ] **Step 3: Write the two prompt templates and `terms_pass.py`**

Each template, in English for both directions like the translate templates, with `{source_variant}` and `{target_variant}` placeholders, says: you prepare the glossary for a literary translation; list only what a translator must render the same way every time — names of people, places and organisations, titles and forms of address, invented or technical terms, recurring fixed phrases; never ordinary vocabulary; give `source` as written in the text in its base form, `target` as its translation into the target variant (the same as `source` when the name stays as it is), `kind`, and a note of at most one sentence; do not repeat a term listed under `<known>` and stay consistent with those; return an empty list when the passage has none; return only the JSON object.

`run_terms_pass` calls `provider.complete(model=…, system=…, user=…, schema=TERMS_SCHEMA, max_tokens=4000, effort=…)`. A term is kept when its fields validate after `normalise` and `any(occurs(source, t, side="source") for t in texts)`.

- [ ] **Step 4: Run and see them pass.**

- [ ] **Step 5: Write the failing job tests** in `tests/jobs/test_glossary_job.py`

Use `imported`, `registry_for`, `deps_for`, `drain` as `tests/jobs/test_translate_job.py` does; the fake reply returns terms taken from the request's text.

- `test_one_task_per_chapter_whose_source_has_text` — a three-chapter EPUB whose second chapter has no text: two `chapter` tasks, each carrying the translated book's chapter id.
- `test_terms_are_stored_as_suggestions_and_the_job_completes` — status `suggested`, origin `ai`; `stats["suggested"]` is the count; usage rows have pass `glossary`; `cost_actual` is the sum.
- `test_later_chapters_are_told_the_known_terms` — the second call's user text lists the first chapter's stored source.
- `test_a_source_that_exists_is_left_as_it_is` — an active hand-made term with the same source keeps its target and status.
- `test_a_refused_chunk_is_skipped_at_once` — `ModelRefusal` on the only chunk: one call, the task done, `stats["refusals"] == 1`, the job completed.
- `test_an_unusable_reply_is_retried_then_skipped` — `ModelOutputError` every time: `MAX_ATTEMPTS` billed calls, then the task done and the job completed.
- `test_cost_cap_pauses_the_job_and_resume_carries_on`
- `test_estimate_glossary` — chunks per chapter in `chapter_chunks`, `per_pass == {"glossary": …}`, the high bound uses 1500 output tokens per call and the low bound 600.
- `test_create_glossary_job_guards` — proofread-only book, source book, no model (`NO_GLOSSARY_MODEL`), a book whose source has no text, and an active translate job each raise `Conflict`; and `create_translation_job` raises `Conflict` while a glossary job is queued.
- `test_the_limit_stops_storing` — with 499 terms, a reply with three good terms stores one.

In `tests/core/test_projects.py`:

- `test_a_glossary_job_leaves_the_stage_alone` — a translation project at `set_up` stays `set_up` with a glossary job queued, running, paused at its cap, failed and completed; `active_job["type"] == "glossary"` while it holds the slot; a later project at `translated` stays `translated`.
- `test_active_job_names_its_type` — a running translate job reports `"translate"`.

- [ ] **Step 6: Run and see them fail.**

- [ ] **Step 7: Implement**

- `estimate.py`: `glossary_chapter_ids` lists the translated book's chapters whose mirrored source chapter (same ordinal in `book.source_book_id`) has a block with non-blank `plain` text. `glossary_chunks` is `chunk_texts` over that source chapter's non-blank block texts, placeholders removed. `estimate_glossary` counts input tokens with `_count` on `build_terms_request(..., known=[])`; low is the cached-system pattern `estimate_translation` uses with 600 output tokens, high is full input with 1500.
- `service.py`: `create_glossary_job` — `type="glossary"`, `passes=["glossary"]`, one `chapter` task per `glossary_chapter_ids`; add `"glossary": "an active job"` to `_ACTIVE_WHAT`.
- `worker.py`: in `_start`, a `glossary` job's chapter task gets `plan.chunks = glossary_chunks(...)` and `plan.source_style`. `_run_chunk` sends `plan.job_type == "glossary"` to a new `_run_glossary_chunk`, shaped like `_run_translate_chunk`: read the known sources in a short session; call `run_terms_pass` with no transaction open, appending every billed call to `paid.calls` before anything can raise (as `_translate_calls` does); `ModelRefusal` → count and store nothing; `ModelOutputError` → re-raise while `plan.attempts + 1 < MAX_ATTEMPTS`, otherwise count `unusable` and store nothing; then one locked write: usage rows with pass `glossary` priced with the configured model of the pass `terms_model` named, `add_suggestions`, `_bump(stats, suggested=…, dropped=…, refusals=…, unusable=…)`, `chunks_done`, and `_complete_task` on the last chunk. Update the module docstring with a paragraph for the glossary job.
- `projects.py`: leave `glossary` out of `latest_job` (`Job.type.notin_(("publish", "glossary"))`); select `Job.type` in `newest_active`; put `"type"` in `active_job`; pass `active_job=False` to `derive_stage` when the active job is a glossary job.

- [ ] **Step 8: Run the job, worker and project suites and see them pass**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider tests/jobs tests/translate tests/core/test_projects.py tests/api/test_projects_api.py`
Expected: all pass.

- [ ] **Step 9: Commit** — `feat: a job that proposes glossary terms from the source book`

---

### Task 5: API and MCP

**Files:**
- Create: `jerome/api/routes_glossary.py`, `jerome/mcp/tools_glossary.py`
- Modify: `jerome/api/app.py`, `jerome/api/schemas.py`, `jerome/api/routes_jobs.py`, the module that imports the MCP tool modules, `jerome/mcp/tools_jobs.py` (the tools that estimate and start jobs accept `glossary`), `README.md`
- Test: `tests/api/test_glossary_api.py`, `tests/api/test_jobs_api.py`, `tests/mcp/test_glossary_tools.py`

**Interfaces:**
- Consumes: everything in `jerome/core/glossary.py`, `create_glossary_job`, `estimate_glossary`, `terms_model`.
- Produces (JSON the web relies on):
  - `GET /v1/books/{id}/glossary` → `{"terms": [Term], "active": int, "suggested": int, "limit": 500, "translation_service": bool}` where `Term` is `{"id", "book_id", "source", "target", "note", "kind", "status", "origin", "occurrences", "created_at", "updated_at"}`
  - `POST /v1/books/{id}/glossary/terms` (201) body `{"source", "target", "note"?, "kind"?}` → `Term`
  - `PATCH /v1/glossary-terms/{term_id}` body with any of `source`, `target`, `note`, `kind`, `status` → `Term`
  - `DELETE /v1/glossary-terms/{term_id}` → 204
  - `POST /v1/books/{id}/glossary/accept-all` → `{"accepted": int}`
  - `POST /v1/books/{id}/glossary/copy` body `{"from_book_id": int}` → `{"added": int, "skipped": int}`
  - `GET /v1/books/{id}/glossary/check` → the dict `check` returns
  - `POST /v1/books/{id}/estimate` and `POST /v1/books/{id}/jobs` accept `"type": "glossary"`
  - MCP tools `get_glossary`, `set_glossary_term`, `delete_glossary_term`, `accept_glossary_suggestions`, `copy_glossary`, `check_glossary`, `suggest_glossary`

- [ ] **Step 1: Write the failing API tests** in `tests/api/test_glossary_api.py`

One test per call above for its success shape, plus: 409 for a duplicate source on POST and on PATCH; the invalid-change status for a bad kind; 409 on a proofread-only book; 404 for an unknown term id; PATCH with `{"note": null}` clears the note while PATCH without `note` keeps it (use the body's set fields: `model_dump(exclude_unset=True)`); `translation_service` is true when the translate pass is a translation service; an unauthenticated call is refused like the other book routes. In `tests/api/test_jobs_api.py`: estimate and create with `type: "glossary"`, create without `max_cost` is a 422, and `_job_json`'s `chunks_total` is filled for a glossary job's tasks.

- [ ] **Step 2: Run and see them fail** (404s).

- [ ] **Step 3: Implement the routes and schemas**, register the router in `jerome/api/app.py` next to the translation router, extend `EstimateIn.type` and `JobIn.type` to accept `glossary` and branch to `estimate_glossary` / `create_glossary_job`. The actor comes from `current_actor` as in `routes_jobs.py`.

- [ ] **Step 4: Run and see them pass.**

- [ ] **Step 5: Write the failing MCP tests** in `tests/mcp/test_glossary_tools.py`, following `tests/mcp/test_translation_tools.py`: each tool answers with the same JSON as its route; `set_glossary_term` without `term_id` adds and with it changes; `suggest_glossary` requires `max_cost` and returns the job; each writing tool records an agent action (`record_action`) with the book id; the tools appear in `tools/list`.

- [ ] **Step 6: Run and see them fail.**

- [ ] **Step 7: Implement `jerome/mcp/tools_glossary.py`** with docstrings written for an agent, in the style of `tools_translation.py` (what the call does, where its ids come from, what it costs, the REST call it mirrors). `suggest_glossary` is annotated like `CALLS_MODEL`. Import the module where the other tool modules are imported so the tools register.

- [ ] **Step 8: Add a "Glossary" section to `README.md`** after the translation section: what it is, the calls and tools, that only accepted terms are used, and that a translation service does not get it.

- [ ] **Step 9: Run the API and MCP suites and see them pass**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider tests/api tests/mcp`
Expected: all pass.

- [ ] **Step 10: Commit** — `feat: glossary over the API and MCP`

---

### Task 6: Web — the Glossary tab and its terms

**Files:**
- Create: `web/src/lib/glossary.ts`, `web/src/components/project/GlossaryTab.tsx`, `web/src/components/project/glossary/Terms.tsx`, `web/src/components/project/glossary/Suggestions.tsx`, `web/src/components/project/glossary/CopyDialog.tsx`
- Modify: `web/src/pages/ProjectPage.tsx`, `web/src/components/project/fixtures.tsx`
- Test: `web/src/components/project/GlossaryTab.test.tsx`

**Interfaces:**
- Consumes: the JSON of Task 5.
- Produces:
  - `web/src/lib/glossary.ts`: `interface GlossaryTerm`, `interface Glossary`, `glossaryKey(bookId: string)`, `glossaryCheckKey(bookId: string)`, `KIND_LABELS: Record<string, string>` (`Person`, `Place`, `Organisation`, `Title`, `Term`)
  - `GlossaryTab({ project }: { project: Project })`, which renders `<Suggestions>`, `<Terms>` and leaves two named slots Task 7 fills: the top row's "Suggest terms with AI" button area and a section after the terms table (render them as the components `SuggestWithAi` and `GlossaryCheck` imported from `./glossary/SuggestWithAi` and `./glossary/Check`; in this task create both files exporting components that render nothing, so Task 7 only fills them in)
  - fixtures: `GLOSSARY` (two active terms, one suggested), `glossaryApi(over)` adding `GET /v1/books/1/glossary` to `pageApi` for a `translateProject()`

- [ ] **Step 1: Write the failing tests** in `GlossaryTab.test.tsx`

Render the project page with `pageApi(…, translateProject())` and open the tab by its role.

- `the tab is there only for a translation project` — absent for `project()`.
- `shows how many terms there are and how many are suggested` — "2 terms", "1 suggested".
- `lists the terms with their translation, note and how often they occur` — a row per active term; the source has class `font-display`; "Used 12×".
- `adds a term by hand` — fill Source and Translation in the Add term form, submit: `POST /v1/books/1/glossary/terms` with `{source, target, note: null, kind: "term"}`; the list refetches.
- `shows the server's refusal for a duplicate` — a 409 body's detail in an alert inside the form.
- `edits a term in place` — Edit, change the translation, Save: `PATCH /v1/glossary-terms/7` with only `{target}`.
- `deletes a term after asking` — the confirm dialog names the term; `DELETE /v1/glossary-terms/7`.
- `accepts a suggestion with the translation as edited` — change the suggestion's translation field, Accept: `PATCH` with `{target: "…", status: "active"}`.
- `rejects a suggestion` — `DELETE`.
- `accepts every suggestion at once` — `POST …/accept-all`, then a toast "Accepted 1 term".
- `copies from another book of the same pair` — the dialog lists only translation projects whose `source_variant` and `variant` share this project's two languages, and not this project; choosing one posts `{from_book_id}` and toasts "Added 31, skipped 4 already here".
- `says what a glossary is for when it is empty` — the empty state names the three ways to fill it.
- `shows the shape of the list while it loads` — a `status` region.
- `notes that a translation service does not get the glossary` — only when `translation_service` is true.

- [ ] **Step 2: Run and see them fail**

Run, from `web/`: `npx vitest run --testTimeout=30000 src/components/project/GlossaryTab.test.tsx`
Expected: the tab is not found.

- [ ] **Step 3: Implement**

`ProjectPage.tsx`: a third `TabsTrigger value="glossary"` and its `TabsContent`, rendered only when `project.work === "translate"`. Use the existing primitives: `Table`, `Button`, `Input`, `Label`, `Dialog`, `AlertDialog`, `NATIVE_SELECT`, `Loading`, `Skeleton`, the `PANEL` card class of `ProjectPage` (export it from there or repeat the class string), `toast` from sonner, `detailOf` for errors. New and accepted rows may use the existing `row-enter` class; add nothing to `index.css`. Every icon-only button has an `aria-label` that names its term. After any write, invalidate `glossaryKey(bookId)` and `glossaryCheckKey(bookId)`.

- [ ] **Step 4: Run the tab's tests, the page's tests and the type check and see them pass**

Run: `npx vitest run --testTimeout=30000 src/components/project src/pages/ProjectPage.test.tsx && npx tsc -p tsconfig.app.json --noEmit`
Expected: all pass, no type errors.

- [ ] **Step 5: Commit** — `feat: a Glossary tab on translation projects`

---

### Task 7: Web — AI proposal, the check, and the start panels

**Files:**
- Modify: `web/src/components/project/glossary/SuggestWithAi.tsx`, `web/src/components/project/glossary/Check.tsx`, `web/src/components/project/TranslationPanel.tsx`, `web/src/components/project/StartPanel.tsx`, `web/src/components/project/AttentionPanel.tsx`, `web/src/components/RunningJobsStrip.tsx`, `web/src/lib/jobs.ts`, `web/src/hooks/useProjects.ts`, `web/src/pages/ProjectPage.tsx`, `web/src/components/project/fixtures.tsx`
- Test: `web/src/components/project/GlossaryTab.test.tsx`, `web/src/components/project/TranslationPanel.test.tsx` (or the file that tests it today), `web/src/lib/jobs.test.ts` (create if absent)

**Interfaces:**
- Consumes: `active_job.type` (Task 4), the estimate and job calls with `type: "glossary"` and the check JSON (Task 5), `GlossaryTab`'s two slots and the fixtures (Task 6).
- Produces:
  - `ActiveJob.type: string` in `useProjects.ts`
  - `jobNoun` returns `"Glossary suggestions"` for `type === "glossary"`; `latestReviewJob` skips glossary jobs; `latestGlossaryJob(jobs)` returns the newest one
  - `AttentionPanel` takes an optional `job?: Job`: when given, it shows that job and makes no job queries of its own
  - `StartPanel` and `TranslationStart` take `blockedBy?: ReactNode`: when set, the Start button is disabled and the node is shown beside it

- [ ] **Step 1: Write the failing tests**

In `GlossaryTab.test.tsx`:

- `asks for a cost limit before the AI reads the book` — the button opens a dialog showing the estimate from `POST /v1/books/1/estimate` with `{type: "glossary"}`; the limit field is prefilled with the high bound rounded up; Start posts `{type: "glossary", max_cost}` to `/v1/books/1/jobs`.
- `shows the proposal's progress while it runs` — with `active_job` of type `glossary` and status `running`: a progressbar with `data-running="true"` and the label "Suggesting glossary terms"; the Suggest button is disabled.
- `keeps fetching the list while the proposal runs` — the glossary query has a refetch interval only while a glossary job is queued or running (assert a second `GET` after advancing fake timers by `POLL_MS`).
- `offers to raise the limit when the proposal paused at its cost limit` — the attention panel with "Glossary suggestions paused at its cost limit"; Resume posts to `/v1/jobs/9/resume`.
- `says so when the last proposal failed` — the latest glossary job `failed` and no active job: the attention panel shows on the tab.
- `lists the paragraphs that use another wording` — "2 paragraphs use another wording", grouped under the term, each with its chapter label, both texts, a link to `/projects/1/preview/{chapter_id}` and Translate again.
- `translates a paragraph again from the check` — posts to `/v1/blocks/{id}/translate`, then refetches the check.
- `shows why a paragraph cannot be translated again` — the 409 detail under that paragraph.
- `says when every translated paragraph uses the glossary`
- `says how many misses are not shown` — total 250: "Showing the first 200 of 250".
- `has no check before anything is translated` — a project whose `translation.done` is 0 and `kept` 0 renders no check section and makes no check request.

In the translation panel's test file:

- `warns that there is no glossary yet` — at `set_up` with an empty glossary: "No glossary yet. Names and terms may be translated differently across chapters." with a link that opens the tab.
- `says how many terms will be used` — "Glossary: 42 terms will be used."
- `says that suggestions waiting are not used` — "7 suggested terms are not accepted and will not be used."
- `cannot start the translation while the glossary proposal holds the book` — Start is disabled and "The glossary proposal is still running. Translation can start when it is done." is shown.
- `cannot start proofreading while the glossary proposal holds the book` — at `translated`.

In `jobs.test.ts`: `jobNoun` for a glossary job; `latestReviewJob` skips it; `latestGlossaryJob` finds it.

- [ ] **Step 2: Run and see them fail.**

- [ ] **Step 3: Implement**

- `SuggestWithAi`: the dialog mirrors `TranslationStart`'s estimate-and-limit form. The tab's top row shows it; under the top row, while the project's `active_job?.type === "glossary"`, show the progress line (`Progress` with `running` when queued or running, chapters done of total, cost so far of the limit) or, when paused, `AttentionPanel` with that job; with no active job and `latestGlossaryJob(jobs)` failed or cancelled, `AttentionPanel` with that job.
- The tab is opened from other panels by making the page's `Tabs` controlled (`value` in state) and passing an `onOpenGlossary` callback down to `TranslationPanel`.
- `Check`: enabled when `(project.translation?.done ?? 0) + (project.translation?.kept ?? 0) > 0`; `GET /v1/books/{id}/glossary/check` under `glossaryCheckKey`.
- `ProjectPage`: `idle` stays `project.active_job === null`; compute `glossaryBusy = project.active_job?.type === "glossary"` and pass the `blockedBy` note to the translation and proofreading start panels; the Overview's main panel shows the same progress line as the tab with a link to it.
- `RunningJobsStrip`: the row's label for a glossary job is "Suggesting glossary terms".

- [ ] **Step 4: Run the whole web suite, the type check and the build and see them pass**

Run, from `web/`: `npx vitest run --testTimeout=30000 && npx tsc -p tsconfig.app.json --noEmit && npm run build`
Expected: all pass; the build succeeds.

- [ ] **Step 5: Run the whole Python suite and see it pass**

Run: `JEROME_TEST_DATABASE_URL=… uv run pytest -q -p no:cacheprovider`
Expected: all pass (tests that need Pango, Tesseract or EPUBCheck skip locally, as before).

- [ ] **Step 6: Commit** — `feat: AI glossary proposals, the glossary check and start-panel notes in the web app`
