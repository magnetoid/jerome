# Translation glossary: one translation per name and term, through the whole book

## Why

A translated book must call the same thing by the same name on page 300 as on page 3. Today
the translation model gets the house style's ignore list (words to keep untranslated) and the
two paragraphs before the passage. Nothing tells it how an earlier chapter rendered a
character's title, a place or a recurring term, so the same source term can come out in
several ways across a book, and the owner finds out only by reading.

The owner asked for a glossary and chose:

- **How it is filled:** the AI proposes terms before the translation, the owner approves them.
- **Scope:** each book has its own glossary, and it can be copied from another book (a series).

## Goals

1. A translation project has a glossary: pairs of a source term and its translation, each with
   an optional note.
2. Before translating, the owner can ask the AI to read the source book and propose terms with
   a translation. Proposals are suggestions until the owner accepts them; the owner can edit,
   accept, reject and add terms by hand.
3. Accepted terms go to the translation model with every passage it translates: in the
   translate job, in "Translate again" for one paragraph, and in the cost estimate.
4. After translating, Jerome lists the paragraphs whose source has a glossary term but whose
   translation does not use the agreed translation, and the owner can translate such a
   paragraph again from that list.
5. A glossary can be copied from another translation project of the same language pair.
6. Everything is also reachable over the API and MCP, like the rest of Jerome.

## Non-goals (this version)

- Sending the glossary to a translation service (DeepL). DeepL needs a glossary object made
  through its own API; that is a later step. The check after translating still works there.
- Replacing words inside an existing translation automatically. A miss is fixed by translating
  the paragraph again or by editing during proofreading.
- "Translate all misses again" in one click.
- A glossary shared by all books, and a glossary on proofread-only projects.
- Learning terms from the owner's decisions during review.
- Treating glossary translations as known words in the spelling check.
- Import and export of a glossary file (CSV, TBX).

## Anti-goals

- A suggested term must never reach the model. Only accepted terms are used.
- The AI proposal must never start a paid run without an estimate and a cost limit the owner
  set, the same as translating and proofreading.
- The glossary must not invalidate the prompt cache between passages of one job: it is part of
  the cached system text, identical for every passage.
- The check must not block anything. It reports; export and proofreading go on as today.
- No change to how proofread-only projects behave or look.

## Approaches

1. **A field on the style sheet** (`glossary: {source: target}` beside `ignore_words`). Least
   code, but a term then has no status, note or origin, so AI proposals would need a second
   place to live, and every proofreading code path would carry data it never uses.
2. **A table of terms per book, with a status** (chosen). A row is `suggested` or `active`.
   Proposals, hand-made terms and copied terms are the same thing in different states, the
   translation reads the active rows, and the list can show counts and notes. One migration.
3. **Only the terms found in a passage, sent in the user message.** Smaller prompts for very
   large glossaries, but it needs source-side matching that is right for inflected German, and
   a missed match silently drops the term. With a cap of 500 terms the whole glossary is a few
   thousand tokens of cached system text, so matching buys nothing here.

Chosen: 2, with the whole active glossary in the cached system text.

## How it works

### Data

New table `glossary_terms` (migration `0015`):

| column | type | notes |
|---|---|---|
| `id` | integer, primary key | |
| `book_id` | FK `books.id`, `ON DELETE CASCADE` | the translated book (the project) |
| `source` | text, 1–200 characters | trimmed, inner whitespace collapsed to one space |
| `target` | text, 1–200 characters | same normalising |
| `note` | text, up to 500 characters, nullable | when the term applies, or who it is |
| `kind` | `person`, `place`, `organisation`, `title`, `term` | default `term` |
| `status` | `suggested` or `active` | |
| `origin` | `manual`, `ai` or `copied` | |
| `created_by` | text | the actor, as elsewhere |
| `created_at`, `updated_at` | timestamptz | |

Unique on (`book_id`, `source`). A book has at most 500 terms in all (both statuses); adding
past that is refused with a Conflict that names the limit.

A glossary exists only on a book with `work = "translate"`. Every glossary call on another
book answers Conflict "book N is not a translation project". A source book is refused the same
way as elsewhere (`ensure_not_source`).

Rejecting a suggestion deletes its row. Running the AI proposal again may propose it again.

### Matching (used for occurrence counts and for the check)

One function decides whether a term occurs in a text:

- The text is compared with marks and placeholders removed (the block's plain text).
- A term matches where its words appear in order, separated by whitespace, starting at a word
  boundary, and where the **last** word may be followed by up to three more letters before the
  next word boundary. So `Warden` matches `Wardens` and `Warden's`; `Hüter` matches `Hüters`
  and `Hütern`.
- Case on the source side: a term that contains an uppercase letter is matched
  case-sensitively (`Order` does not match `order`); an all-lowercase term matches any casing
  (`warden` matches `Warden`).
- On the translation side the comparison is always case-insensitive, and a word before the
  last that ends in `e`, `em`, `en`, `er` or `es` may take another of these endings or none,
  as a German adjective does, with at least three letters left: `dunkles Haus` matches
  `dunklen Haus`, and `Grauer Orden` matches `Grauen Ordens`. The last word keeps the rule
  above, so `Roderich` does not match `Roderick`.
- Typographic apostrophes (’ ʼ ‘) compare as `'`, and text compares in Unicode NFC.
- In the check, a paragraph is not checked for a term whose every match in the source lies
  inside the match of a longer active term (`Roderick` inside `Roderick Usher`); the longer
  term is checked there instead. Occurrence counts still count every match.

This is a deliberate approximation. It will miss irregular forms (umlaut plurals such as
`Vater` → `Väter`) and will then report a miss that is not one. The check is a list to look
at, not a gate, so a false report costs a glance.

### What the model gets

The prompt templates do not change. When the book has at least one active term, the system
text gains a glossary section after the ignore list: a paragraph of instruction (English for
an English source, German for a German source, like the ignore list's heading) and the terms.
The instruction says, in substance:

> Glossary: the list below gives the agreed translation of names and terms. Whenever a source
> term appears, use its translation, inflected as the grammar of the target sentence requires.
> A note says when the term applies. Never use another translation for a listed term. Where
> the glossary and the ignore list disagree about a word, the glossary wins.

The terms follow as a JSON list of `{"source", "target", "note"}` objects, sorted by `source`
then `id`, with `note` left out when empty. With no active term the section is left out
entirely, so a book without a glossary sends byte for byte what it sends today.

The glossary is read once per task plan in the worker (where the style sheets are read), once
per "Translate again" call, and once per estimate. A change made while a job runs takes effect
from the next chapter task.

A translation service (a provider with `translate_texts`) is called as today, without the
glossary.

### The AI proposal

A new job type `glossary` on the translated book:

- **Tasks:** one `chapter` task per chapter whose **source** chapter has text, in book order.
  The task carries the translated book's chapter id (clients never see the source book); the
  worker reads the mirrored source chapter, as translation does. Each task reads its chapter's blocks in chunks of about 6000 words (the existing
  chunker with a larger target) and makes one model call per chunk.
- **Model:** the `translate` pass's model; when that pass is a translation service, the `ai`
  pass's model. With neither available the job cannot be created (Conflict, as for a missing
  translation model). `local_only` books follow the same rule as translation.
- **Prompt:** a new template per direction. The model is told to list only what a translator
  must render the same way every time: names of people, places and organisations, titles and
  forms of address, invented or technical terms, and recurring fixed phrases. Not ordinary
  vocabulary. For each it returns `source` (as written in the text, in its base form),
  `target` (its translation into the target variant; the same as `source` when the name stays
  as it is), `kind`, and a short `note`. The request also carries the terms the book already
  has (both statuses) as "already listed: do not repeat", so later chapters stay consistent
  with earlier ones.
- **Reply schema:** `{"terms": [{"source", "target", "kind", "note"}]}`, strict.
- **Storing:** each returned term is normalised and validated (lengths, kind); invalid ones
  are dropped. A term whose `source` does not occur in the chapter's text by the matching rule
  above is dropped (the model made it up). The rest are inserted as `suggested`, origin `ai`,
  with `ON CONFLICT (book_id, source) DO NOTHING`; inserting stops at the 500 limit.
- **Cost:** usage rows carry the pass name `glossary`; cost caps, pause at the cap, cancel and
  resume work as for a translate job. A refused chunk is skipped at once and counted in the
  job's stats. An unusable reply is retried with the task, as translation does, and skipped on
  the task's last attempt. Neither fails the job; other errors (network, no key) fail the task
  as they do today.
- **Estimate:** `POST /v1/books/{id}/estimate` accepts `type: "glossary"`: input tokens counted
  as for translation, output assumed at 600 tokens per call for the low bound and 4000 for the
  high bound.
- **Slot:** it holds the book's one active job slot, so a translation cannot start while it
  runs, and it cannot start while another job runs.
- **Stage:** a `glossary` job never changes the project's stage: it is left out of the
  "latest job" the stage is derived from, and the stage is derived as if no job were active.
  Unlike `publish`, it is reported as the project's `active_job`, which gains a `type` field,
  so the running-jobs strip and the project page show it with the label "Suggesting glossary
  terms". It is not the project's latest review job on the web either.
- **When:** allowed at any stage of a translation project once the source is imported.

### After translating: the check

`GET /v1/books/{id}/glossary/check` computes, on read, every pair of (active term, translated
block) where the block's translation status is `done`, the source block's text matches the
term's `source`, and the block's current text does not match the term's `target`. The current
text is the block's text with accepted and edited proofreading suggestions applied, as the
preview and the export read it; the list shows that text. Terms whose `target`
equals their `source` are checked the same way. It returns the misses in book order, each with
the term, the chapter, the block id and the two texts, capped at 200 with the true total
beside them.

Nothing is stored.

"Translate again" from the list calls the existing `POST /v1/blocks/{id}/translate`, which now
sends the glossary. Its existing rules stay: it is refused for a block that has proofreading
suggestions or while a job is active, and the list shows that refusal as it does elsewhere.

### API

All under the existing auth; write calls are recorded with their actor like other writes.

| call | does |
|---|---|
| `GET /v1/books/{id}/glossary` | the terms (suggested first, then active, each by `source`), each with `occurrences` (source blocks matching it), plus `active` and `suggested` counts and whether the translate pass is a translation service |
| `POST /v1/books/{id}/glossary/terms` | add a term by hand (`source`, `target`, `note?`, `kind?`): `active`, origin `manual`. 409 when the source term exists |
| `PATCH /v1/glossary-terms/{term_id}` | change `source`, `target`, `note`, `kind`, or `status` to `active` (accept). 409 when the new source exists |
| `DELETE /v1/glossary-terms/{term_id}` | remove a term, or reject a suggestion |
| `POST /v1/books/{id}/glossary/accept-all` | every suggestion becomes active; returns the count |
| `POST /v1/books/{id}/glossary/copy` | body `from_book_id`: copy the active terms of another translation project whose source and target **languages** match; terms whose `source` already exists here are skipped; copies are `active`, origin `copied`. Returns added and skipped counts. Conflict when the languages differ or the limit would be passed |
| `GET /v1/books/{id}/glossary/check` | the misses, as above |
| jobs | the existing job-creation and estimate calls accept `type: "glossary"` with `max_cost` |

MCP tools, mirroring the calls: `get_glossary`, `set_glossary_term` (add or change),
`delete_glossary_term`, `accept_glossary_suggestions`, `copy_glossary`, `check_glossary`,
`suggest_glossary` (starts the job; takes `max_cost`).

### Web

A third tab, **Glossary**, on the project page, shown only for translation projects.

- **Top row:** "N terms" and, when there are any, "M suggested"; buttons **Suggest terms with
  AI**, **Copy from another book**, **Add term**.
- **Suggest terms with AI** opens a dialog like the translation start: the estimate, a cost
  limit field prefilled from the estimate's high bound, Start. While the job runs the tab shows
  its progress bar (running style) and the suggestions appear as chapters finish (the list
  refetches while the job is active).
- **Suggestions** (when any): a card listing each one as source → an editable translation
  field, kind, note, occurrences, with **Accept** and **Reject**; **Accept all** above. An
  edited translation is saved by Accept.
- **Terms:** a table (Source, Translation, Note, Used ×N) with edit in place and delete.
  Source terms are set in the display face like other book text. New rows use the existing
  row-enter motion; nothing new in the motion layer.
- **Copy from another book** opens a dialog with the translation projects of the same language
  pair; choosing one copies and reports "Added 31, skipped 4 already here".
- **Check** (once any paragraph is translated): "All translated paragraphs use the glossary",
  or "14 paragraphs use another wording" with the list grouped by term: chapter, the source
  sentence around the term, the translated paragraph, **Translate again**, and a link to the
  chapter's preview. More than 200 misses shows "Showing the first 200 of N".
- **A paused, failed or cancelled glossary job** shows on the tab with the same actions other
  jobs have (resume, raise the limit and resume, cancel), reusing the existing attention
  panel. It never sends the project to "Needs attention".
- **While a glossary job holds the book's slot** (queued, running or paused at its cap), the
  Overview shows its progress line and the Start buttons for translation and proofreading are
  disabled with a note saying why and a link to the tab.
- **Empty state:** what a glossary is for, and the three ways to fill it.
- **Translation service note:** when the translate pass is a translation service, one line
  says the service does not get the glossary and the check still lists the misses.
- **Translation start panel** (stage `set_up`): one line under the estimate. No terms: "No
  glossary yet. Names and terms may be translated differently across chapters." with a link to
  the tab. Terms: "Glossary: 42 terms will be used." With suggestions waiting: "7 suggested
  terms are not accepted and will not be used."

Loading uses the shared `Loading` skeletons. Every control works by keyboard and has an
accessible name; errors show as the existing inline alerts.

## Calls I made (the owner can overrule)

1. Rejecting a suggestion deletes it; the AI may propose it again on a later run.
2. The whole active glossary goes to the model with every passage, capped at 500 terms per
   book, instead of only the terms found in the passage.
3. The check is a report computed on read with approximate matching, and never blocks export
   or proofreading.
4. DeepL does not get the glossary in this version; the page says so.
5. A name that stays as written can be a glossary term whose translation equals its source; it
   is not added to the ignore list automatically.
6. Copying takes active terms only, from a project of the same language pair (variants may
   differ, for example en-GB and en-US sources).
7. The AI proposal uses the translate model, or the `ai` model when translating is done by a
   translation service.
8. A glossary job leaves the project's stage alone.
9. Case rule for matching: a term with an uppercase letter is matched case-sensitively.

## Answers to the builder check

1. *Where does a paused or failed glossary job show, if the stage does not change?* On the
   Glossary tab, with resume, raise limit and cancel; the Overview disables Start while the
   slot is held. See "Stage" and "Web".
2. *Which translated text does the check judge?* The current text: the block with accepted and
   edited suggestions applied.
3. *Is a refused chunk retried?* No: skipped at once. Only an unusable reply is retried.
4. *Which chapter id do the tasks carry?* The translated book's; the source chapter is read
   through the mirror.
5. *A word on the ignore list and in the glossary with another translation?* Allowed; the
   instruction says the glossary wins.

## Left to the builder

- Where the glossary travels in code (a parameter beside the two style sheets, or a field the
  translation's own request object carries); the proofreading paths must not need it.
- The exact wording of the prompt paragraph, the German heading and the two proposal templates,
  within the rules above.
- Whether occurrence counts are computed with one compiled pattern per term or one pass per
  block; a book of 150 000 words with 500 terms must answer `GET glossary` in under two
  seconds.
- Layout details of the tab within the existing design system.

## Tests that must exist

- Matching: the suffix rule, the case rule, multi-word terms, word boundaries (`art` does not
  match `party`), text with marks and placeholders.
- Terms: add, change, accept, reject, accept all, duplicate source (409), length and kind
  validation, the 500 limit, refusal on a proofread-only book and on a source book.
- Prompt: no active term gives byte-for-byte today's system text; active terms appear sorted
  after the ignore list; suggested terms never appear; the system text is identical across two
  chunks of one job.
- Translate job, "Translate again" and the translation estimate all send the glossary.
- A translation service is called without it.
- Projects: a running, paused and failed glossary job leaves the stage as it was; `active_job`
  carries its type.
- Check: a paragraph fixed by an accepted suggestion is no longer a miss.
- Prompt: the glossary instruction says it wins over the ignore list.
- Proposal job: a refusal is not retried; an unusable reply is retried and then skipped.
- Proposal job: one task per source chapter with text, terms stored as suggestions, a term not
  in the chapter dropped, an existing source term left as it is, the limit, usage recorded as
  `glossary`, a refusal skipped without failing the job, the cost cap pausing it, the fallback
  to the `ai` model, the Conflict with no model, the slot shared with translation, and the
  stage unchanged while it runs.
- Estimate with `type: "glossary"`.
- Copy: same pair, other pair refused, existing terms skipped, only active terms copied.
- Check: a miss, a hit with an inflected form, a `kept`, `flagged` or `pending` block ignored,
  the cap of 200 with the total.
- MCP: each tool, and that `suggest_glossary` needs `max_cost`.
- Web: the tab only on translation projects; suggestions accepted with an edited translation;
  reject; accept all; add, edit, delete; the dialog's estimate and start; progress while the
  job runs; copy dialog; the check list with "Translate again" and its refusal message; the
  three lines on the translation start panel; the translation-service note; empty and loading
  states.
